from triage_agent.gemini_route import prompts


def test_prompt_routes_by_task_weight_with_grok_as_front_line():
    issue = {"number": 5, "title": "Fix parser", "body": "[TO] [CLAUDE] small bug", "labels": []}
    system, user = prompts(issue, ("CLAUDE", "GROK"))
    assert "task weight" in system
    assert "GROK is the always-on front-line coder" in system
    assert "simple and medium" in system
    assert "reserved for heavy tasks" in system
    assert "choose GROK" in system
    assert "CLAUDE|GROK" in system
    assert "[TO] [CLAUDE]" in user


def test_prompt_has_no_weight_guidance_when_only_one_agent_is_allowed():
    issue = {"number": 5, "title": "Fix parser", "body": "", "labels": []}
    for only in (("CLAUDE",), ("GROK",)):
        system, _user = prompts(issue, only)
        assert "task weight" not in system
        assert only[0] in system
