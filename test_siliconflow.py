import requests
import sys

API_KEY = sys.argv[1]

# Test 1: user info
try:
    r = requests.get(
        "https://api.siliconflow.cn/v1/user/info",
        headers={"Authorization": f"Bearer {API_KEY}"},
        timeout=15
    )
    print(f"User info status: {r.status_code}")
    print(r.text[:500])
except Exception as e:
    print(f"User info error: {e}")

print("\n---\n")

# Test 2: ASR with tiny wav
import wave
with wave.open("test_tiny.wav", "w") as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(16000)
    w.writeframes(b'\x00\x00' * 16000)

try:
    with open("test_tiny.wav", "rb") as f:
        r = requests.post(
            "https://api.siliconflow.cn/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {API_KEY}"},
            data={"model": "FunAudioLLM/SenseVoiceSmall"},
            files={"file": ("test.wav", f, "audio/wav")},
            timeout=30
        )
    print(f"ASR test status: {r.status_code}")
    print(r.text[:500])
except Exception as e:
    print(f"ASR error: {e}")
