import requests
import operator
import json
import asyncio
import httpx
import argparse
from langgraph.graph import StateGraph, START, END
from typing import TypedDict, Annotated
from datetime import datetime
from ddgs import DDGS
from bs4 import BeautifulSoup
from prompts import AGENT_ROLES, DEFAULT_ROLE

# ── Ollama API ──────────────────────────────────────────────────────────────
def call_ollama(model_name: str, prompt: str) -> str:
    """Send prompt to local Ollama instance and return response text."""
    url = "http://localhost:11434/api/generate"
    payload = {"model": model_name, "options": {"num_ctx": 16384}, "prompt": prompt, "stream": False}
    try:
        response = requests.post(url, json=payload)
        data = response.json()
        
        # Log performance metrics for each inference call
        metrics = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "model": data.get("model"), 
            "prompt_tokens": data.get("prompt_eval_count"),
            "response_tokens": data.get("eval_count"),
            "total_seconds": round(data.get("total_duration", 0) / 1e9, 2),
            "load_seconds": round(data.get("load_duration", 0) / 1e9, 2),
        }
        with open("metrics.txt", "a", encoding="utf-8") as f:
            f.write(json.dumps(metrics) + "\n")
            
        return data["response"].strip()
    except Exception as e:
        try:
            print("RAW RESPONSE:", repr(response.json()))
        except:
            print("Response unavailable, request may have failed.")
        return f"api_error: {str(e)}"

# ── Argument Parser ─────────────────────────────────────────────────────────
def parse_args():
    """Parse CLI arguments: --role selects the analyst persona, --target narrows the search."""
    parser = argparse.ArgumentParser(description="Agentic Web Intelligence Pipeline (AWIP) - Multi-Sector Data Analyzer")

    parser.add_argument(
        "--role", 
        type=str, 
        default="cyber_analyst",
        choices=["cyber_analyst", "medical_analyst", "financial_analyst", "legal_auditor"],
        help="The professional persona for the agent (e.g., 'cyber_analyst', 'legal_auditor')"
    )
    parser.add_argument(
        "--target", 
        type=str, 
        default="",
        help="The specific entity or topic to investigate (e.g., 'Microsoft', 'Moderna', 'Federal Reserve', 'GDPR')"
    )
    return parser.parse_args()

# ── State Definition ────────────────────────────────────────────────────────
class WebAgentState(TypedDict):
    """LangGraph state shared across all pipeline nodes."""
    url_list: list
    user_task: str
    search_query: str    
    system_prompt: str    
    scraped_content: str
    agent_response: str
    transcript: Annotated[list, operator.add]  # Append-only audit log

# ── Node 1: URL Generator ───────────────────────────────────────────────────
def url_generator_node(state: WebAgentState):
    """Search the web via DuckDuckGo and return a list of real URLs to scrape."""
    search_query = state["search_query"]
    real_urls = []
    
    print(f"SEARCHING WEB FOR: {search_query}")
    
    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(search_query, timelimit='y', region='wt-wt', max_results=5))
            for r in results:
                real_urls.append(r['href'])
        print(f"FOUND {len(real_urls)} REAL URLS: {real_urls}")
        
    except Exception as e:
        print(f"SEARCH ENGINE ERROR: {str(e)}")
    
    return {
        "url_list": real_urls,
        "transcript": [f"Executed search for: {search_query}\n"]
    }

# ── Node 2: Web Fetcher ─────────────────────────────────────────────────────
async def fetch_single_url(client: httpx.AsyncClient, url: str):
    """Fetch a single URL asynchronously. Returns raw HTML or None on failure."""
    print(f"FETCHING: {url}")
    try:
        response = await client.get(url, timeout=10.0)
        response.raise_for_status() 
        return response.text
    except httpx.TimeoutException:
        print(f"TIMEOUT - {url} did not respond.")
        return None
    except Exception as e:
        print(f"NETWORK ERROR - {url}: {str(e)}")
        return None

async def web_fetcher_node(state: WebAgentState):
    """
    Fetch all URLs concurrently using asyncio.gather.
    Architectural decision: all I/O requests are fired simultaneously to the OS kernel,
    eliminating sequential wait time. return_exceptions=True ensures one failed URL
    does not abort the remaining fetches.
    """
    url_list = state.get("url_list", [])
    scraped_contents = []

    if not url_list:
        return {"transcript": ["No URLs to fetch.\n"]}

    async with httpx.AsyncClient() as client:
        tasks = [fetch_single_url(client, url) for url in url_list]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        for res in results:
            if isinstance(res, Exception):
                continue 
            if res is not None:
                cleaned_data = clean_html_content(res)
                if cleaned_data is not None:
                    scraped_contents.append(cleaned_data)

        print(f"SUCCESSFULLY FETCHED {len(scraped_contents)}/{len(url_list)} URLS.")

        # Drop sites until total fits within the character budget
        MAX_CHARS = 45000
        
        def get_total_len(lst):
            return len("\n\n".join(lst))
            
        while get_total_len(scraped_contents) > MAX_CHARS:
            if len(scraped_contents) > 1: 
                scraped_contents.pop()
                print(f"[WARNING] Limit exceeded. Dropped last site. Remaining: {len(scraped_contents)}")
            else:
                print(f"[WARNING] Single site exceeds {MAX_CHARS} chars. Truncating to safe limit.")
                scraped_contents[0] = scraped_contents[0][:MAX_CHARS]
                break
                
        if not scraped_contents:
            return {
                "scraped_content": "",
                "transcript": ["[ABORTED] Data integrity risk due to size limit.\n"]
            }
                
        safe_text = "\n\n".join(scraped_contents)
            
    return {
        "scraped_content": safe_text,
        "transcript": [f"Fetched {len(scraped_contents)} URLs. Total chars: {len(safe_text)}\n"]
    }

# ── Node 3: LLM Agent ───────────────────────────────────────────────────────
def llama_agent_node(state: WebAgentState):
    """
    Send scraped content to the local LLM for structured analysis.
    Skips inference if no content was fetched to prevent hallucination on empty input.
    """
    if not state["scraped_content"]:
        return {
            "agent_response": "No data could be fetched. Please try again.",
            "transcript": ["Agent skipped: no scraped content.\n"]
        }

    task = state["user_task"]
    content = state["scraped_content"]
    history = "\n".join(state["transcript"])
    prompt = state["system_prompt"]

    final_prompt = f"""
    {prompt}
    Previous context:
    {history}
    You are an AI assistant analyzing web content.
    User Task: {task}
    
    Website Content:
    {content}
    
    Execute the user task based ONLY on the provided website content.
    """
    
    print("Sending context to Llama3.1...\n")
    agent_output = call_ollama("llama3.1:latest", final_prompt)
    
    log_entry = f"Agent Response:\n{agent_output}\n"
    print(log_entry.strip())
    
    return {
        "agent_response": agent_output,
        "transcript": [log_entry]
    }

# ── Node 4: Save Log ────────────────────────────────────────────────────────
def save_log_node(state: WebAgentState):
    """Persist the full pipeline transcript to disk as an audit log."""
    with open("agent_audit_log.txt", "w", encoding="utf-8") as f:
        f.write("".join(state["transcript"]))
    print("LOG SAVED: agent_audit_log.txt\n")
    return state

# ── HTML Cleaner ────────────────────────────────────────────────────────────
def clean_html_content(raw_html):
    """
    Strip noise from raw HTML: removes scripts, nav, footer elements.
    Also filters out articles older than last year using meta publication date.
    Returns sanitized text wrapped in <INTERNET_DATA> tags, or None if outdated.
    """
    soup = BeautifulSoup(raw_html, "html.parser")
    
    # Discard outdated content based on article publication date
    date_tag = soup.find("meta", property="article:published_time")
    if date_tag:
        published = date_tag.get("content", "")
        published_year = int(published[:4])
        if published_year < datetime.now().year - 1:
            print(f"OUTDATED CONTENT SKIPPED: {published_year}")
            return None
    
    for tag in soup(["script", "style", "nav", "footer", "aside"]):
        tag.decompose()
        
    target_tags = soup.find_all(["p", "pre", "code", "article"])
    extracted_text = " ".join([tag.get_text(strip=True) for tag in target_tags])
    
    # Wrap in XML-style tag to clearly separate internet data from prompt instructions
    safe_payload = f"<INTERNET_DATA>\n{extracted_text}\n</INTERNET_DATA>"
    return safe_payload

# ── Graph Definition ────────────────────────────────────────────────────────
builder = StateGraph(WebAgentState)

builder.add_node("url_generator", url_generator_node)
builder.add_node("web_fetcher", web_fetcher_node)
builder.add_node("llama_agent", llama_agent_node)
builder.add_node("save_log", save_log_node)

builder.add_edge(START, "url_generator")
builder.add_edge("url_generator", "web_fetcher")
builder.add_edge("web_fetcher", "llama_agent")
builder.add_edge("llama_agent", "save_log")
builder.add_edge("save_log", END)

workflow = builder.compile()

# ── Entry Point ─────────────────────────────────────────────────────────────
async def run_app():
    async for event in workflow.astream(initial_state):
        print(event)

if __name__ == "__main__":
    args = parse_args()
    role_data = AGENT_ROLES.get(args.role, AGENT_ROLES[DEFAULT_ROLE])
    
    # Combine target with role's base search query
    if args.target:
        final_search_query = f"{args.target} {role_data['base_search']}"
    else:
        final_search_query = f"{role_data['base_search']}"

    print(f"[*] INITIALIZING ROLE: {role_data['description']}")
    print(f"[*] TARGET QUERY: {final_search_query}")
    
    initial_state = {
        "url_list": [],
        "user_task": args.target,
        "search_query": final_search_query,
        "system_prompt": role_data["system_prompt"],
        "scraped_content": "",
        "agent_response": "",
        "transcript": ["SYSTEM STARTING\n"]
    }
    asyncio.run(run_app())