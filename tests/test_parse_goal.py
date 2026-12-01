import pathlib

from dsh.completion import parse_goal, VerificationError

def test_parse_goal_empty_block(tmp_path):
    # Create a GOAL.md file with an empty managed block
    content = """# Sample Goal

<!-- icarus:tasks -->
<!-- /icarus:tasks -->
"""
    # Directly parse the string without reading from a file
    tasks = parse_goal(content)
    assert isinstance(tasks, list)
    assert len(tasks) == 0

def test_parse_goal_invalid_block_raises(tmp_path):
    # Missing end marker should raise VerificationError
    content = """# Sample Goal

<!-- icarus:tasks -->
- [ ] `some/file.py` :: Do something
"""
    try:
        parse_goal(content)
        assert False, "Expected VerificationError"
    except VerificationError:
        pass