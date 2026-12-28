"""Core data models for the ORCA batch GUI.

Design notes:
- A Batch owns many Molecules and one workflow template.
- Each Molecule has one Job per StageSpec, so a failed stage never removes
  the record of earlier successful stages.
- Every model can be serialised to plain dicts for JSON persistence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class JobStatus(str, Enum):
    """Lifecycle of a single ORCA job."""

    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    BLOCKED = "blocked"  # an upstream stage has not finished yet
    SKIPPED = "skipped"  # user explicitly disabled this stage for this molecule


@dataclass
class StageSpec:
    """One calculation stage in a workflow.

    Attributes:
        key: Stable identifier, used as the job dict key.
        label: Human-readable name shown in the UI.
        keywords: ORCA simple keywords, e.g. ["Opt", "B3LYP", "def2-SVP"].
        blocks: Verbatim ORCA percent blocks, one string per block.
        guess_from: Stage key whose .gbw file becomes this stage's initial guess.
        geometry_from: Stage key whose final geometry is reused. None means the
            molecule's initial XYZ is used.
    """

    key: str
    label: str
    keywords: list[str]
    blocks: list[str] = field(default_factory=list)
    charge: int = 0
    multiplicity: int = 1
    guess_from: str | None = None
    geometry_from: str | None = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "keywords": list(self.keywords),
            "blocks": list(self.blocks),
            "charge": self.charge,
            "multiplicity": self.multiplicity,
            "guess_from": self.guess_from,
            "geometry_from": self.geometry_from,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StageSpec":
        return cls(
            key=data["key"],
            label=data.get("label", data["key"]),
            keywords=list(data.get("keywords", [])),
            blocks=list(data.get("blocks", [])),
            charge=int(data.get("charge", 0)),
            multiplicity=int(data.get("multiplicity", 1)),
            guess_from=data.get("guess_from"),
            geometry_from=data.get("geometry_from"),
            note=data.get("note", ""),
        )


@dataclass
class Job:
    """Runtime state of one ORCA calculation."""

    stage_key: str
    status: JobStatus = JobStatus.PENDING
    inp_path: str | None = None
    out_path: str | None = None
    gbw_path: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    error: str = ""

    def mark_running(self) -> None:
        self.status = JobStatus.RUNNING
        self.started_at = _utc_now()
        self.error = ""

    def mark_done(self, gbw_path: str | None = None) -> None:
        self.status = JobStatus.DONE
        self.finished_at = _utc_now()
        if gbw_path:
            self.gbw_path = gbw_path

    def mark_failed(self, message: str) -> None:
        self.status = JobStatus.FAILED
        self.finished_at = _utc_now()
        self.error = message[:2000]

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage_key": self.stage_key,
            "status": self.status.value,
            "inp_path": self.inp_path,
            "out_path": self.out_path,
            "gbw_path": self.gbw_path,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Job":
        return cls(
            stage_key=data["stage_key"],
            status=JobStatus(data.get("status", JobStatus.PENDING.value)),
            inp_path=data.get("inp_path"),
            out_path=data.get("out_path"),
            gbw_path=data.get("gbw_path"),
            started_at=data.get("started_at"),
            finished_at=data.get("finished_at"),
            error=data.get("error", ""),
        )


@dataclass
class Molecule:
    """One molecule travelling through a workflow."""

    id: str
    initial_xyz: str
    jobs: dict[str, Job] = field(default_factory=dict)
    note: str = ""

    def job_for(self, stage_key: str) -> Job:
        if stage_key not in self.jobs:
            self.jobs[stage_key] = Job(stage_key=stage_key)
        return self.jobs[stage_key]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "initial_xyz": self.initial_xyz,
            "jobs": {k: v.to_dict() for k, v in self.jobs.items()},
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Molecule":
        return cls(
            id=data["id"],
            initial_xyz=data.get("initial_xyz", ""),
            jobs={k: Job.from_dict(v) for k, v in data.get("jobs", {}).items()},
            note=data.get("note", ""),
        )


@dataclass
class Batch:
    """A batch of molecules processed with one workflow template."""

    id: str
    workflow_key: str
    root_dir: str
    molecules: list[Molecule] = field(default_factory=list)
    created_at: str = field(default_factory=_utc_now)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "workflow_key": self.workflow_key,
            "root_dir": self.root_dir,
            "molecules": [m.to_dict() for m in self.molecules],
            "created_at": self.created_at,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Batch":
        return cls(
            id=data["id"],
            workflow_key=data["workflow_key"],
            root_dir=data.get("root_dir", ""),
            molecules=[Molecule.from_dict(m) for m in data.get("molecules", [])],
            created_at=data.get("created_at", _utc_now()),
            note=data.get("note", ""),
        )
