import importlib
import json
import sqlite3


def reload_runtime(monkeypatch, tmp_path):
    monkeypatch.setenv("COURSE_ANALYZER_DB", str(tmp_path / "tasks.db"))
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setenv("HOST", "127.0.0.1")
    monkeypatch.setenv("PORT", "5001")

    import settings
    import task_queue
    import app

    importlib.reload(settings)
    importlib.reload(task_queue)
    importlib.reload(app)
    return settings, task_queue, app


def test_settings_env_overrides_config(monkeypatch, tmp_path):
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path / "from-env"))
    monkeypatch.setenv("MAX_CONCURRENT", "7")
    monkeypatch.setenv("LLM_API_KEY", "env-key")
    monkeypatch.setenv("ASR_MIMO_KEYS", "k1,k2")

    import settings
    importlib.reload(settings)
    cfg = settings.load_config()

    assert cfg["output_dir"] == str(tmp_path / "from-env")
    assert cfg["max_concurrent"] == 7
    assert cfg["llm"]["api_key"] == "env-key"
    assert cfg["asr"]["providers"]["mimo"]["api_keys"] == ["k1", "k2"]


def test_local_source_requires_explicit_allowlist(monkeypatch, tmp_path):
    _, _, app_mod = reload_runtime(monkeypatch, tmp_path)
    video = tmp_path / "video.mp4"
    video.write_bytes(b"fake")

    ok, error = app_mod.validate_source(str(video))
    assert not ok
    assert "ALLOW_LOCAL_FILES" in error

    monkeypatch.setenv("ALLOW_LOCAL_FILES", "1")
    monkeypatch.setenv("LOCAL_VIDEO_DIRS", str(tmp_path))
    _, _, app_mod = reload_runtime(monkeypatch, tmp_path)
    ok, error = app_mod.validate_source(str(video))
    assert ok
    assert error == ""


def test_recover_tasks_restores_all_non_terminal_stages(monkeypatch, tmp_path):
    _, tq, _ = reload_runtime(monkeypatch, tmp_path)
    for stage in ["running", "downloading", "transcribing", "summarizing", "saving", "retrying"]:
        tq.update_task(stage, source="s", title=stage, stage=stage)
    tq.update_task("completed", source="s", stage="completed")
    tq.update_task("failed", source="s", stage="failed")

    recovered = tq.recover_tasks()

    assert recovered == 6
    assert all(tq.get_task(stage)["stage"] == "queued" for stage in ["running", "downloading", "transcribing", "summarizing", "saving", "retrying"])
    assert tq.get_task("completed")["stage"] == "completed"
    assert tq.get_task("failed")["stage"] == "failed"


def test_queue_stats_include_all_stages(monkeypatch, tmp_path):
    _, tq, _ = reload_runtime(monkeypatch, tmp_path)
    for stage in ["queued", "downloading", "transcribing", "summarizing", "retrying", "irrelevant"]:
        tq.update_task(stage, source="s", title=stage, stage=stage)

    stats = tq.get_queue_stats()

    assert stats["queued"] == 1
    assert stats["downloading"] == 1
    assert stats["transcribing"] == 1
    assert stats["summarizing"] == 1
    assert stats["retrying"] == 1
    assert stats["irrelevant"] == 1
    assert stats["active"] == 4
    assert stats["total"] == 6


def test_health_has_no_cleanup_side_effect(monkeypatch, tmp_path):
    _, tq, app_mod = reload_runtime(monkeypatch, tmp_path)
    tq.update_task("old", source="s", stage="completed", updated_at=1)
    tq.save_knowledge_points("old", ["point"], [], "source")

    before = tq.get_queue_stats()["completed"]
    resp = app_mod.app.test_client().get("/health")
    after = tq.get_queue_stats()["completed"]

    assert resp.status_code == 200
    assert before == after == 1


def test_tasks_api_is_light_and_task_api_has_summary(monkeypatch, tmp_path):
    _, tq, app_mod = reload_runtime(monkeypatch, tmp_path)
    summary = {"title": "T", "overview": "O", "bulletPoints": ["A"]}
    tq.update_task(
        "done",
        source="s",
        title="T",
        stage="completed",
        transcript="very large transcript",
        transcript_chars=21,
        summary_json=json.dumps(summary, ensure_ascii=False),
    )

    client = app_mod.app.test_client()
    tasks = client.get("/api/tasks").get_json()
    detail = client.get("/api/task/done").get_json()

    assert "transcript" not in tasks[0]
    assert tasks[0]["transcript_chars"] == 21
    assert detail["summary"] == summary


def test_detail_rejects_path_traversal(monkeypatch, tmp_path):
    _, _, app_mod = reload_runtime(monkeypatch, tmp_path)
    resp = app_mod.app.test_client().get("/api/detail/..%5Csecret?dir=output")
    assert resp.status_code == 400
