"""One rule for every role: a decision that is too much to do well in one go is split by the role itself.

`BaseDriver.decide` offers it with every decision big enough to gain. The role either answers, or names the axis and
the parts of its own job (`JobSplit`). The parts run at the same time as fresh sessions of the same role, each with
only the inputs it covers, and each may split again. The answers are joined by code where the job is a list (an
audit's criteria), else by one short turn of the role that split. Code adds only facts to judge by (`Job`) and the
limits: here the smallest job worth offering; depth, number of parts and money in `sutra.orchestrator.parts`.
"""

from __future__ import annotations

import asyncio
import itertools
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import Field, ValidationError

from sutra.core.documents import JobPart, JobSplit
from sutra.core.domain import Model, Role
from sutra.core.tools import ROLE_BUILTIN_TOOLS
from sutra.core.views import UnitRunner, UnitView
from sutra.vsm.prompts import shared_turn
from sutra.vsm.structured import schema_of

if TYPE_CHECKING:
    from sutra.vsm.drivers.base import BaseDriver

SMALL_JOB = 5_000  # characters of input; below this one session always holds the whole job
NAMED_INPUT = 1_000  # characters; shorter inputs go to every part
PART_TRIES = 2
PORTS = itertools.cycle(range(42_000, 48_000, 10))  # ten for each part that can run things
LEFT_OUT = "(left out: another part covers it)"
FIELD = "split_job"


class PartAnswer(Model):
    """What a part gives when the role itself joins the parts."""

    answer: str = Field(description="All the whole answer needs from your part: findings, names, numbers, reasons")


@dataclass(frozen=True)
class Job:
    """What one decision works through, so that its role can judge and split it."""

    items: dict[str, str]  # what parts can cover: id -> how the role is told about it
    size: int  # characters to read, files included
    narrow: Callable[[list[str]], dict[str, Any]]  # `decide`'s arguments for a part that covers these items
    facts: str = ""
    join: Callable[[JobSplit, list], Any] | None = None  # by code; every item must then be covered


@dataclass(frozen=True)
class Part:
    """Marks a decision as one part of a split."""

    call_id: str  # the call that split
    title: str
    brief: str
    preface: str  # goes before the turn's prompt


def text_job(values: dict[str, Any]) -> Job:
    """A decision over texts: the parts cover its long inputs by name, and the role joins their answers."""
    long = {k: f"{k} ({len(v):,} characters)" for k, v in values.items() if isinstance(v, str) and len(v) >= NAMED_INPUT}
    return Job(items=long, size=sum(len(v) for v in values.values() if isinstance(v, str)),
               narrow=lambda covers: {k: LEFT_OUT for k in long if covers and k not in covers})


def offer(runner: UnitRunner, job: Job | None, prompts_dir: str | None) -> tuple[str, int]:
    """The lines that offer a split and the most parts allowed, or ("", 0) when this decision can't split."""
    limit = getattr(runner, "max_parts", None)  # a runner without it (tests) runs every decision whole
    most = limit() if limit is not None and job is not None and job.size >= SMALL_JOB else 0
    if not most:
        return "", 0
    return "\n" + shared_turn(
        "split_offer", prompts_dir, facts=job.facts or f"{job.size:,} characters to read", most=most,
        items="\n".join(f"- {i}" for i in job.items.values()) or "- (nothing by name)"), most


def offered_schema(schema: dict) -> dict:
    """The decision's schema with the split as its first, optional field."""
    field = {**schema_of(JobSplit), "description": "Only instead of an answer: your job is too much for one go. Sutra "
             "then ignores the other fields, so put a placeholder in the required ones"}
    return {**schema, "properties": {FIELD: field, **schema.get("properties", {})}}


def read_split(raw: dict, job: Job, most: int) -> tuple[JobSplit | None, list[str]]:
    """The split in a raw answer, if it has one, and what is wrong with it."""
    if not raw.get(FIELD):
        return None, []
    try:
        split = JobSplit.model_validate(raw[FIELD])
    except ValidationError as e:
        return None, [f"{FIELD}.{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors()]
    problems = [] if 2 <= len(split.parts) <= most else [f"{FIELD}: give 2 to {most} parts"]
    if job.join is not None:
        covered = {i for p in split.parts for i in p.covers}
        if missing := [i for i in job.items if i not in covered]:
            problems.append(f"{FIELD}: no part covers {', '.join(missing)}")
        problems += [f"{FIELD}: part \"{p.title}\" must cover ids from the list, and only those" for p in split.parts
                     if not p.covers or set(p.covers) - job.items.keys()]
    return split, problems


async def run_parts(driver: BaseDriver, runner: UnitRunner, view: UnitView, turn: str, model: type, job: Job,
                    split: JobSplit, call_id: str, *, role: Role, purpose: str, values: dict[str, Any], within: Part | None) -> list:
    """Every part's answer, in order. A part that fails is tried once more, alone."""

    async def one(n: int, p: JobPart, part_runner: UnitRunner) -> Any:
        brief = p.brief if within is None else f"{p.brief}\n(Inside the part \"{within.title}\": {within.brief})"
        part = Part(call_id, p.title, brief, shared_turn(
            "part", driver.prompts_dir, axis=split.axis, title=p.title, brief=brief,
            own=own_place(view, f"{call_id}-{n}") if "Bash" in ROLE_BUILTIN_TOOLS[role] else "",
            answer="" if job.join else "Put what you find in answer; leave the final decision to the turn that joins "
                                       "the parts.") + "\n")
        for left in reversed(range(PART_TRIES)):
            try:
                return await driver.decide(part_runner, view, turn, model if job.join else PartAnswer, role=role,
                                           purpose=f"{purpose}: {p.title}", ephemeral=True, part=part,
                                           **{**values, **job.narrow(p.covers)})
            except RuntimeError:  # a DriverError: the call failed, or gave no usable answer
                if not left:
                    raise

    async with runner.parts(role, call_id, purpose, split) as runners:
        done = await asyncio.gather(*(one(n, p, r) for n, (p, r) in enumerate(zip(split.parts, runners, strict=True), 1)),
                                    return_exceptions=True)  # the others finish, whatever happens to one
    for d in done:
        if isinstance(d, BaseException):
            raise d
    return done


def own_place(view: UnitView, name: str) -> str:
    """A part that can run things gets its own folder and ports."""
    folder = Path(view.project.workspace) / view.unit.path / "scratch" / name
    folder.mkdir(parents=True, exist_ok=True)
    port = next(PORTS)
    return (f"Other parts run beside you on the same files. Write only in {folder}; if a check changes files (a build, a "
            f"database), copy what it needs there and run the copy. Use only ports {port} to {port + 9}, and stop what "
            "you start.")


def joined(split: JobSplit, answers: list[PartAnswer]) -> str:
    return "\n\n".join(f"### {p.title}\n{a.answer.strip()}" for p, a in zip(split.parts, answers, strict=True))
