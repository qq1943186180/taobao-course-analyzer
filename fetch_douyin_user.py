"""Fetch all 2026 videos from 威sir运营实战 Douyin channel and add to TCA queue."""
import requests, json, sqlite3, time, re, os, sys
from datetime import datetime

SEC_UID = "MS4wLjABAAAAyzwfSN3vNPUHPLcuWbsBoXJTUDp7jASju-7RnPWOLg8taCs86uFCmF_ah6HtX7Ms"
CHANNEL_NAME = "威sir运营实战"
DB_PATH = os.path.join(os.path.dirname(__file__), "dist", "data", "tca.db")

headers = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Referer': 'https://www.douyin.com/',
}

def fetch_videos(max_pages=50):
    """Fetch videos from Douyin user page using web scraping."""
    videos = []
    cursor = 0
    
    for page in range(max_pages):
        api_url = "https://www.douyin.com/aweme/v1/web/aweme/post/"
        params = {
            'sec_user_id': SEC_UID,
            'count': 20,
            'max_cursor': cursor,
            'aid': 6383,
            'cookie_enabled': 'true',
            'platform': 'PC',
            'downlink': '10',
        }
        
        try:
            resp = requests.get(api_url, params=params, headers=headers, timeout=15)
            if resp.status_code != 200:
                print(f"Page {page}: HTTP {resp.status_code}")
                break
            
            data = resp.json()
            aweme_list = data.get('aweme_list', [])
            
            if not aweme_list:
                print(f"Page {page}: No more videos")
                break
            
            for item in aweme_list:
                desc = item.get('desc', '')
                create_time = item.get('create_time', 0)
                aweme_id = item.get('aweme_id', '')
                
                if create_time:
                    dt = datetime.fromtimestamp(create_time)
                    year = dt.year
                else:
                    year = 0
                
                videos.append({
                    'id': aweme_id,
                    'title': desc,
                    'create_time': create_time,
                    'year': year,
                    'url': f"https://www.douyin.com/video/{aweme_id}"
                })
            
            cursor = data.get('max_cursor', 0)
            has_more = data.get('has_more', 0)
            
            print(f"Page {page}: got {len(aweme_list)} videos, cursor={cursor}, has_more={has_more}")
            
            if not has_more:
                break
            
            time.sleep(1)
            
        except Exception as e:
            print(f"Page {page} error: {e}")
            break
    
    return videos


def add_to_queue(videos):
    """Add videos to TCA SQLite queue."""
    if not os.path.exists(DB_PATH):
        print(f"DB not found: {DB_PATH}")
        return 0
    
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    
    # Check existing
    c.execute("SELECT url FROM tasks")
    existing = {row[0] for row in c.fetchall()}
    
    added = 0
    for v in videos:
        url = v['url']
        if url in existing:
            continue
        
        title = v['title'][:200]
        c.execute(
            "INSERT INTO tasks (url, title, status, platform, created_at) VALUES (?, ?, 'pending', 'douyin', ?)",
            (url, title, datetime.now().isoformat())
        )
        existing.add(url)
        added += 1
    
    conn.commit()
    conn.close()
    return added


if __name__ == '__main__':
    print(f"Fetching videos from {CHANNEL_NAME}...")
    videos = fetch_videos()
    print(f"\nTotal fetched: {len(videos)}")
    
    # Filter 2026 videos
    v2026 = [v for v in videos if v['year'] >= 2026]
    print(f"2026 videos: {len(v2026)}")
    
    # Show first 10
    for v in v2026[:10]:
        dt = datetime.fromtimestamp(v['create_time']).strftime('%Y-%m-%d') if v['create_time'] else 'unknown'
        print(f"  [{dt}] {v['title'][:60]}")
    
    if v2026:
        added = add_to_queue(v2026)
        print(f"\nAdded {added} new videos to queue")
    else:
        print("\nNo 2026 videos found via API. Trying to add all videos...")
        added = add_to_queue(videos)
        print(f"Added {added} new videos to queue")
