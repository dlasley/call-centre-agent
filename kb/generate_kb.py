#!/usr/bin/env python3
"""Generate Kaya Connect knowledge base and load into Pinecone with OpenAI embeddings.

Usage:
    # Generate JSON only (no API calls):
    python3 kb/generate_kb.py --json-only

    # Generate embeddings and upsert to Pinecone:
    OPENAI_API_KEY=sk-... PINECONE_API_KEY=pcsk-... python3 kb/generate_kb.py --upload

    # Use a specific index name:
    OPENAI_API_KEY=sk-... PINECONE_API_KEY=pcsk-... python3 kb/generate_kb.py --upload --index kaya-connect-kb
"""

import argparse
import json
import os
import sys
from pathlib import Path

KB_FILE = Path(__file__).parent / "kaya_connect_kb_articles.json"


def load_articles() -> list[dict]:
    with open(KB_FILE) as f:
        return json.load(f)


def generate_json_only(output_path: Path):
    articles = load_articles()
    with open(output_path, "w") as f:
        json.dump(articles, f, indent=2)
    print(f"✅ {len(articles)} articles saved → {output_path}")


def get_embeddings(
    texts: list[str],
    api_key: str,
    model: str = "text-embedding-3-small",
    batch_size: int = 5,
) -> list[list[float]]:
    import time
    import urllib.request

    url = "https://api.openai.com/v1/embeddings"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    all_embeddings = []
    total_tokens = 0

    for i in range(0, len(texts), batch_size):
        batch = texts[i : i + batch_size]
        batch_num = i // batch_size + 1
        total_batches = (len(texts) + batch_size - 1) // batch_size
        print(f"   Batch {batch_num}/{total_batches} ({len(batch)} texts)...")

        payload = json.dumps({"input": batch, "model": model}).encode()
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")

        for attempt in range(5):
            try:
                with urllib.request.urlopen(req) as resp:
                    result = json.loads(resp.read().decode())
                break
            except urllib.error.HTTPError as e:
                body = e.read().decode() if e.fp else ""
                if e.code == 429 and attempt < 4:
                    wait = 2 ** (attempt + 1)
                    print(f"   Rate limited, waiting {wait}s...")
                    time.sleep(wait)
                else:
                    print(f"   HTTP {e.code}: {body[:300]}")
                    raise

        sorted_data = sorted(result["data"], key=lambda x: x["index"])
        all_embeddings.extend([item["embedding"] for item in sorted_data])
        total_tokens += result["usage"]["total_tokens"]

        if i + batch_size < len(texts):
            time.sleep(3)

    print(f"   Total tokens used: {total_tokens} ({model})")
    return all_embeddings


def upload_to_pinecone(
    index_name: str,
    openai_api_key: str,
    pinecone_api_key: str,
    model: str,
    cloud: str = "aws",
    region: str = "us-east-1",
):
    import time
    import urllib.request

    articles = load_articles()
    texts = [f"{a['title']}\n\n{a['content']}" for a in articles]
    print(f"⏳ Embedding {len(texts)} articles via OpenAI {model}...")
    embeddings = get_embeddings(texts, openai_api_key, model)
    dim = len(embeddings[0])

    pinecone_headers = {
        "Api-Key": pinecone_api_key,
        "Content-Type": "application/json",
    }

    # Create serverless index
    print(f"⏳ Creating Pinecone index '{index_name}' ({dim}d, cosine, {cloud}/{region})...")
    create_payload = json.dumps({
        "name": index_name,
        "dimension": dim,
        "metric": "cosine",
        "spec": {
            "serverless": {
                "cloud": cloud,
                "region": region,
            }
        },
    }).encode()

    req = urllib.request.Request(
        "https://api.pinecone.io/indexes",
        data=create_payload,
        headers=pinecone_headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req) as resp:
            index_info = json.loads(resp.read().decode())
            host = index_info.get("host", "")
            print(f"   Index created. Host: {host}")
    except urllib.error.HTTPError as e:
        body = e.read().decode() if e.fp else ""
        if e.code == 409:
            print("   Index already exists, fetching host...")
            req2 = urllib.request.Request(
                f"https://api.pinecone.io/indexes/{index_name}",
                headers=pinecone_headers,
                method="GET",
            )
            with urllib.request.urlopen(req2) as resp:
                index_info = json.loads(resp.read().decode())
                host = index_info.get("host", "")
                print(f"   Host: {host}")
        else:
            print(f"   HTTP {e.code}: {body[:300]}")
            raise

    # Wait for index to be ready
    print("⏳ Waiting for index to be ready...")
    for _ in range(30):
        req3 = urllib.request.Request(
            f"https://api.pinecone.io/indexes/{index_name}",
            headers=pinecone_headers,
            method="GET",
        )
        with urllib.request.urlopen(req3) as resp:
            status = json.loads(resp.read().decode())
        if status.get("status", {}).get("ready"):
            print("   Index is ready.")
            break
        time.sleep(5)

    # Upsert vectors
    print(f"⏳ Upserting {len(articles)} vectors...")
    vectors = []
    for article, vector in zip(articles, embeddings):
        vectors.append({
            "id": str(article["id"]),
            "values": vector,
            "metadata": {
                "title": article["title"],
                "content": article["content"],
                "category": article["category"],
                "text": f"{article['title']}\n\n{article['content']}",
            },
        })

    upsert_payload = json.dumps({"vectors": vectors}).encode()
    req4 = urllib.request.Request(
        f"https://{host}/vectors/upsert",
        data=upsert_payload,
        headers=pinecone_headers,
        method="POST",
    )
    with urllib.request.urlopen(req4) as resp:
        result = json.loads(resp.read().decode())
        print(f"   Upserted: {result.get('upsertedCount', '?')} vectors")

    print(f"✅ {len(vectors)} vectors uploaded to index '{index_name}'")
    print(f"\n   Set these in n8n credentials:")
    print(f"   Pinecone API Key: (your key)")
    print(f"   Index name: {index_name}")


def main():
    parser = argparse.ArgumentParser(description="Generate Kaya Connect KB for Pinecone")
    parser.add_argument("--json-only", action="store_true", help="Export articles as plain JSON (no embeddings)")
    parser.add_argument("--upload", action="store_true", help="Generate embeddings and upload to Pinecone")
    parser.add_argument("--index", default="kaya-connect-kb", help="Pinecone index name")
    parser.add_argument("--model", default="text-embedding-3-small", help="OpenAI embedding model")
    parser.add_argument("--cloud", default="aws", help="Pinecone serverless cloud (aws/gcp/azure)")
    parser.add_argument("--region", default="us-east-1", help="Pinecone serverless region")
    parser.add_argument("--output-dir", default="kb", help="Output directory for --json-only")
    args = parser.parse_args()

    if not any([args.json_only, args.upload]):
        parser.print_help()
        sys.exit(1)

    if args.json_only:
        output_dir = Path(args.output_dir)
        output_dir.mkdir(exist_ok=True)
        generate_json_only(output_dir / "kaya_connect_kb_articles.json")
        return

    openai_key = os.environ.get("OPENAI_API_KEY")
    pinecone_key = os.environ.get("PINECONE_API_KEY")
    if not openai_key:
        print("❌ OPENAI_API_KEY environment variable required")
        sys.exit(1)
    if not pinecone_key:
        print("❌ PINECONE_API_KEY environment variable required")
        sys.exit(1)

    upload_to_pinecone(args.index, openai_key, pinecone_key, args.model, args.cloud, args.region)


if __name__ == "__main__":
    main()
