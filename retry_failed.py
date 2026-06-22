#!/usr/bin/env python
"""Retry all failed BV1TJJp6tEhL tasks via /api/analyze with 1.5s intervals."""
import json, time, urllib.request, sys

def main():
    resp = urllib.request.urlopen('http://127.0.0.1:5001/api/tasks', timeout=15)
    all_tasks = json.loads(resp.read().decode())
    failed = [t for t in all_tasks if t.get('task_id','').startswith('BV1TJJp6tEhL_p') and t.get('stage') == 'failed']
    failed.sort(key=lambda t: int(t['task_id'].split('_p')[1]))

    print(f"Retrying {len(failed)} failed tasks with 1.5s intervals...")
    sys.stdout.flush()

    success = 0
    errors = 0
    for i, task in enumerate(failed):
        data = json.dumps({
            'source': task['source'],
            'title': task.get('title', '')
        }).encode('utf-8')

        req = urllib.request.Request('http://127.0.0.1:5001/api/analyze', data=data, headers={
            'Content-Type': 'application/json'
        })

        try:
            resp = urllib.request.urlopen(req, timeout=15)
            result = json.loads(resp.read().decode())
            status = result.get('status', 'unknown')
            print(f"  [{i+1}/{len(failed)}] {task['task_id']}: {status}")
            success += 1
        except Exception as e:
            print(f"  [{i+1}/{len(failed)}] {task['task_id']}: ERROR - {e}")
            errors += 1
        sys.stdout.flush()

        if i < len(failed) - 1:
            time.sleep(1.5)

    print(f"\nDone: {success} queued, {errors} errors")

if __name__ == '__main__':
    main()
