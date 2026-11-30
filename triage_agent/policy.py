"""Fail-closed policy checks for task intake and execution targets."""

from __future__ import annotations

from pathlib import PurePosixPath


class PolicyViolation(ValueError):
    """A task violates a hard safety or scope boundary."""


class TriagePolicy:
    # Entire Icarus tree is excluded from writes by this first isolated runtime.
    # .github is excluded so triage cannot rewrite its own or other workflows.
    DENIED_PREFIXES = (".git", ".github", "icarus", "dsh/cordis")
    DENIED_FILES = {".env", ".env.local", ".env.production"}
    DENIED_CAPABILITIES = {"github.issue.close"}

    def validate_task(self, task) -> None:
        if not task.task_id.strip():
            raise PolicyViolation("task_id is required")
        if not task.title.strip():
            raise PolicyViolation("title is required")
        if not task.description.strip():
            raise PolicyViolation("description is required")
        if not task.proposed_by.strip():
            raise PolicyViolation("proposed_by is required")
        if len(set(task.capabilities)) != len(task.capabilities):
            raise PolicyViolation("capabilities must not contain duplicates")
        for capability in task.capabilities:
            if not capability.strip():
                raise PolicyViolation("capability names must be non-empty")
            if capability in self.DENIED_CAPABILITIES:
                raise PolicyViolation(f"forbidden capability: {capability}")
        for target in task.target_paths:
            self.validate_target_path(target)

    def validate_target_path(self, raw_path: str) -> None:
        if not raw_path or not raw_path.strip():
            raise PolicyViolation("target path must be non-empty")
        normal = raw_path.replace("\\", "/")
        path = PurePosixPath(normal)
        if path.is_absolute() or normal.startswith("/"):
            raise PolicyViolation(f"absolute target path is forbidden: {raw_path}")
        if any(part in ("", ".", "..") for part in normal.split("/")):
            raise PolicyViolation(f"non-canonical target path is forbidden: {raw_path}")
        if str(path) in self.DENIED_FILES or path.name in self.DENIED_FILES:
            raise PolicyViolation(f"protected configuration file: {raw_path}")
        parts = tuple(part.lower() for part in path.parts)
        for prefix in self.DENIED_PREFIXES:
            denied = tuple(prefix.lower().split("/"))
            if parts[:len(denied)] == denied:
                raise PolicyViolation(f"protected path prefix: {prefix}/")
