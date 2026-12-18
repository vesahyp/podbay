from podbay import mood


def test_calm_prompts_score_nothing():
    assert mood.score(["please add a test for the parser", "looks good, ship it"]) == 0
    assert not mood.is_hot(["why does the build use node 18?"])  # a real question, not a complaint


def test_one_swear_word_makes_a_session_hot_in_either_language():
    assert mood.is_hot(["how the fuck is this still not working"])
    assert mood.is_hot(["no perkele, taas sama virhe"])


def test_soft_signals_need_company():
    assert not mood.is_hot(["this is still wrong"])  # 0.3
    assert mood.is_hot(["this is STILL wrong?! again!!"])  # shout + two clusters + two retries


def test_code_and_urls_do_not_count():
    assert mood.score(["run `make BUILD_FAST=1` and see https://x.test/BROKEN?!"]) == 0
    assert mood.score(["```\nERROR BROKEN again!!\n```"]) == 0


def test_newer_prompts_weigh_more_and_old_heat_fades():
    heated_then_calm = ["what the fuck", "ok", "thanks", "add a test", "and docs", "nice", "ship it"]
    assert not mood.is_hot(heated_then_calm)  # the swearing fell out of the window
    recent = ["ok", "fine", "what the fuck"]
    assert mood.is_hot(recent)
    older = ["what the fuck", "ok", "fine"]
    assert mood.score(older) == 0.25  # the same word three prompts back


def test_prompts_are_collected_from_the_transcript_tail(tmp_path):
    import json

    from podbay.sources import tail_read_transcript

    records = [
        {"type": "user", "message": {"content": "first prompt"}, "timestamp": "2026-10-03T10:00:00Z"},
        {"type": "user", "isMeta": True, "message": {"content": "meta noise"}, "timestamp": "2026-10-03T10:00:01Z"},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "out"}]}, "timestamp": "2026-10-03T10:00:02Z"},
        {"type": "user", "message": {"content": "<command-name>/clear</command-name>"}, "timestamp": "2026-10-03T10:00:03Z"},
        {"type": "user", "isSidechain": True, "message": {"content": "subagent prompt"}, "timestamp": "2026-10-03T10:00:04Z"},
        {"type": "user", "message": {"content": [{"type": "text", "text": "second prompt"}]}, "timestamp": "2026-10-03T10:00:05Z"},
    ]
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")

    assert tail_read_transcript(path)["user_prompts"] == ["first prompt", "second prompt"]


def test_head_jeeves_thread_counts_only_the_users_words():
    from podbay.mood import head_jeeves_user_prompts
    prompts = [
        '/head-jeeves phone 0001 #6 sora, on "Six: improvements": wtf is this still broken',
        "/head-jeeves phone 0002 head-jeeves: status",
        "/head-jeeves event x: X has a question for Head Jeeves. ffs",
        "podbay event x: X has finished. damn",
        "/compact Keep everything",
        "Why is this STILL not live",
    ]
    assert head_jeeves_user_prompts(prompts) == ["wtf is this still broken", "status", "Why is this STILL not live"]


def test_a_heated_head_jeeves_thread_gets_a_checkup():
    from datetime import datetime
    from podbay import hal
    from podbay.model import Session
    now = datetime(2026, 12, 18, 9, 0)

    def head(prompts):
        s = Session(session_id="hj", pid=1, cwd="/x", name="head-jeeves", name_source="set", status="idle",
                    started_at=now, updated_at=now, status_updated_at=now)
        s.recent_prompts = prompts
        return s

    memory = hal.Memory()
    hal.remarks(memory, [head(["podbay event a: a has finished. ffs ffs"])], {}, now)  # podbay's words: calm
    assert memory.newly_heated == []
    hal.remarks(memory, [head(["/head-jeeves phone 1 head-jeeves: ffs, stop guessing"])], {}, now)
    assert memory.newly_heated == ["hj"]
