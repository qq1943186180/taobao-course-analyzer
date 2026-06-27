import urllib.request, json, ssl, subprocess, base64, os, sys

proxy_handler = urllib.request.ProxyHandler({
    "http": "http://127.0.0.1:7890",
    "https": "http://127.0.0.1:7890",
})
opener = urllib.request.build_opener(proxy_handler)
urllib.request.install_opener(opener)
print("✅ 代理已设置")

ctx = ssl.create_default_context()
try:
    import certifi
    ctx.load_verify_locations(certifi.where())
except:
    pass

API_KEY = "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"

# 用 ffmpeg 生成带人声的测试音频（用 talc 滤镜生成语音模拟）
ffmpeg = r"C:\ffmpeg\ffmpeg-8.1.1-essentials_build\bin\ffmpeg.exe"
test_wav = r"C:\Users\Admin\taobao-course-analyzer\output\_tmp\asr_test.wav"
os.makedirs(os.path.dirname(test_wav), exist_ok=True)

# 生成一个 2 秒的音频（用 noise + lowpass 模拟人声频率范围）
cmd = [ffmpeg, "-y", "-f", "lavfi", "-i", "aevalsrc=sin(2*PI*200*t)+sin(2*PI*400*t)+sin(2*PI*600*t):d=2",
       "-ac", "1", "-ar", "16000", test_wav]
print("生成测试音频...")
r = subprocess.run(cmd, capture_output=True, text=True)
print(f"  生成结果: {r.returncode}")

if not os.path.exists(test_wav):
    print("❌ 音频生成失败")
    sys.exit(1)

with open(test_wav, "rb") as f:
    audio_bytes = f.read()
audio_b64 = base64.b64encode(audio_bytes).decode()
print(f"  音频大小: {len(audio_bytes)} 字节, base64: {len(audio_b64)} 字符")

# 测试: input_audio 格式（OpenAI 标准）
print("\n=== 测试: input_audio 格式 ===")
payload = json.dumps({
    "model": "minimaxai/minimax-m3",
    "messages": [{
        "role": "user",
        "content": [
            {"type": "input_audio", "input_audio": {"data": audio_b64, "format": "wav"}},
            {"type": "text", "text": "请用中文描述这段音频的内容"}
        ]
    }],
    "max_tokens": 200,
}).encode()

print(f"  请求体大小: {len(payload)/1024:.1f} KB")
req = urllib.request.Request(
    "https://integrate.api.nvidia.com/v1/chat/completions",
    data=payload,
    headers={"Content-Type": "application/json", "Authorization": f"Bearer {API_KEY}"}
)
try:
    resp = urllib.request.urlopen(req, timeout=60, context=ctx)
    result = json.loads(resp.read())
    content = result["choices"][0]["message"]["content"]
    print(f"✅ 成功! 模型回复:\n{content[:500]}")
except Exception as e:
    print(f"❌ 失败: {e}")
    if hasattr(e, "read"):
        try:
            body = e.read()
            print(f"  响应: {body[:500]}")
        except: pass
