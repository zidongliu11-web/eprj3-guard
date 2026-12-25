"""Semantic .eprj3 diff and 3-way Git merge engine with ticket management and conflict detection."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from .models import DiffEntry, Eprj3Project, LogRecord, MergeConflict, MergeResult
from .parser import write_log_records


def _record_label(rec: LogRecord) -> str:
    for key in ("designator", "net", "name"):
        val = rec.inner.get(key)
        if val:
            return f"{rec.record_type}:{val}"
    return f"{rec.record_type}:{rec.record_id}"


def diff_projects(
    left: Eprj3Project,
    right: Eprj3Project,
    ignore_ticket_only: bool = True,
) -> list[DiffEntry]:
    """Compute semantic object-level diff between two .eprj3 projects."""
    left_files = left.all_records_by_file()
    right_files = right.all_records_by_file()
    all_paths = sorted(set(left_files) | set(right_files))
    entries: list[DiffEntry] = []

    for rel_path in all_paths:
        l_map = {r.record_id: r for r in left_files.get(rel_path, [])}
        r_map = {r.record_id: r for r in right_files.get(rel_path, [])}
        for rec_id in sorted(set(l_map) | set(r_map)):
            l_rec = l_map.get(rec_id)
            r_rec = r_map.get(rec_id)
            if l_rec is None and r_rec is not None:
                entries.append(
                    DiffEntry(
                        file=rel_path,
                        record_id=rec_id,
                        record_type=r_rec.record_type,
                        change_type="ADDED",
                        label=_record_label(r_rec),
                        field_changes={"*": {"before": None, "after": r_rec.inner}},
                    )
                )
            elif r_rec is None and l_rec is not None:
                entries.append(
                    DiffEntry(
                        file=rel_path,
                        record_id=rec_id,
                        record_type=l_rec.record_type,
                        change_type="REMOVED",
                        label=_record_label(l_rec),
                        field_changes={"*": {"before": l_rec.inner, "after": None}},
                    )
                )
            elif l_rec is not None and r_rec is not None:
                field_changes: dict[str, dict[str, Any]] = {}
                all_keys = sorted(set(l_rec.inner) | set(r_rec.inner))
                for k in all_keys:
                    lv = l_rec.inner.get(k)
                    rv = r_rec.inner.get(k)
                    if lv != rv:
                        field_changes[k] = {"before": lv, "after": rv}
                if field_changes:
                    entries.append(
                        DiffEntry(
                            file=rel_path,
                            record_id=rec_id,
                            record_type=r_rec.record_type,
                            change_type="MODIFIED",
                            label=_record_label(r_rec),
                            field_changes=field_changes,
                        )
                    )
                elif l_rec.ticket != r_rec.ticket and not ignore_ticket_only:
                    entries.append(
                        DiffEntry(
                            file=rel_path,
                            record_id=rec_id,
                            record_type=r_rec.record_type,
                            change_type="TICKET_ONLY",
                            label=_record_label(r_rec),
                            field_changes={
                                "ticket": {"before": l_rec.ticket, "after": r_rec.ticket}
                            },
                        )
                    )
    return entries


def merge_projects(
    base: Eprj3Project,
    ours: Eprj3Project,
    theirs: Eprj3Project,
) -> MergeResult:
    """Perform semantic 3-way merge of EasyEDA Pro .eprj3 projects.

    - Non-overlapping record additions/deletions/edits are auto-merged.
    - Disjoint field edits on the same record are auto-merged with monotonic ticket bump.
    - Conflicting edits on the same record & field (or modify-vs-delete) are reported
      as structured MergeConflict entries without silent data loss.
    """
    base_files = base.all_records_by_file()
    ours_files = ours.all_records_by_file()
    theirs_files = theirs.all_records_by_file()
    all_paths = sorted(set(base_files) | set(ours_files) | set(theirs_files))

    merged_files: dict[str, list[LogRecord]] = {}
    conflicts: list[MergeConflict] = []
    auto_merged_count = 0
    added_count = 0
    removed_count = 0

    for rel_path in all_paths:
        b_list = base_files.get(rel_path, [])
        o_list = ours_files.get(rel_path, [])
        t_list = theirs_files.get(rel_path, [])

        b_map = {r.record_id: r for r in b_list}
        o_map = {r.record_id: r for r in o_list}
        t_map = {r.record_id: r for r in t_list}

        # Preserve deterministic ordering: base order -> ours additions -> theirs additions
        ordered_ids: list[str] = []
        seen: set[str] = set()
        for lst in (b_list, o_list, t_list):
            for rec in lst:
                if rec.record_id not in seen:
                    seen.add(rec.record_id)
                    ordered_ids.append(rec.record_id)

        out_records: list[LogRecord] = []
        line_no = 1

        for rec_id in ordered_ids:
            b_rec = b_map.get(rec_id)
            o_rec = o_map.get(rec_id)
            t_rec = t_map.get(rec_id)

            # Case 1: Added in ours only
            if b_rec is None and o_rec is not None and t_rec is None:
                out_records.append(_with_line(o_rec, line_no))
                line_no += 1
                added_count += 1
                auto_merged_count += 1
                continue

            # Case 2: Added in theirs only
            if b_rec is None and t_rec is not None and o_rec is None:
                out_records.append(_with_line(t_rec, line_no))
                line_no += 1
                added_count += 1
                auto_merged_count += 1
                continue

            # Case 3: Added in both
            if b_rec is None and o_rec is not None and t_rec is not None:
                if o_rec.inner == t_rec.inner:
                    out_records.append(_with_line(o_rec, line_no))
                    line_no += 1
                    added_count += 1
                    auto_merged_count += 1
                else:
                    conflicts.append(
                        MergeConflict(
                            file=rel_path,
                            record_id=rec_id,
                            record_type=o_rec.record_type,
                            field="*",
                            base_value=None,
                            ours_value=o_rec.inner,
                            theirs_value=t_rec.inner,
                            reason="Both branches added the same record_id with different contents.",
                        )
                    )
                    out_records.append(_with_line(o_rec, line_no))
                    line_no += 1
                continue

            # Case 4: Existed in base
            assert b_rec is not None
            if o_rec is None and t_rec is None:
                removed_count += 1
                auto_merged_count += 1
                continue
            if o_rec is None and t_rec is not None:
                if t_rec.inner == b_rec.inner:
                    removed_count += 1
                    auto_merged_count += 1
                else:
                    conflicts.append(
                        MergeConflict(
                            file=rel_path,
                            record_id=rec_id,
                            record_type=b_rec.record_type,
                            field="*",
                            base_value=b_rec.inner,
                            ours_value=None,
                            theirs_value=t_rec.inner,
                            reason="Deleted in 'ours' but modified in 'theirs'.",
                        )
                    )
                    out_records.append(_with_line(t_rec, line_no))
                    line_no += 1
                continue
            if t_rec is None and o_rec is not None:
                if o_rec.inner == b_rec.inner:
                    removed_count += 1
                    auto_merged_count += 1
                else:
                    conflicts.append(
                        MergeConflict(
                            file=rel_path,
                            record_id=rec_id,
                            record_type=b_rec.record_type,
                            field="*",
                            base_value=b_rec.inner,
                            ours_value=o_rec.inner,
                            theirs_value=None,
                            reason="Modified in 'ours' but deleted in 'theirs'.",
                        )
                    )
                    out_records.append(_with_line(o_rec, line_no))
                    line_no += 1
                continue

            # Both sides kept the record: field-level 3-way merge
            assert o_rec is not None and t_rec is not None
            if o_rec.inner == t_rec.inner:
                chosen = o_rec if o_rec.ticket >= t_rec.ticket else t_rec
                out_records.append(_with_line(chosen, line_no))
                line_no += 1
                if o_rec.inner != b_rec.inner:
                    auto_merged_count += 1
                continue

            if o_rec.inner == b_rec.inner:
                out_records.append(_with_line(t_rec, line_no))
                line_no += 1
                auto_merged_count += 1
                continue

            if t_rec.inner == b_rec.inner:
                out_records.append(_with_line(o_rec, line_no))
                line_no += 1
                auto_merged_count += 1
                continue

            # Both modified: merge field-by-field
            merged_inner: dict[str, Any] = {}
            all_keys = sorted(set(b_rec.inner) | set(o_rec.inner) | set(t_rec.inner))
            rec_had_conflict = False
            for k in all_keys:
                bv = b_rec.inner.get(k)
                ov = o_rec.inner.get(k)
                tv = t_rec.inner.get(k)
                if ov == tv:
                    if ov is not None:
                        merged_inner[k] = ov
                elif ov == bv:
                    if tv is not None:
                        merged_inner[k] = tv
                elif tv == bv:
                    if ov is not None:
                        merged_inner[k] = ov
                else:
                    rec_had_conflict = True
                    conflicts.append(
                        MergeConflict(
                            file=rel_path,
                            record_id=rec_id,
                            record_type=b_rec.record_type,
                            field=k,
                            base_value=bv,
                            ours_value=ov,
                            theirs_value=tv,
                            reason=f"Conflicting edits to field '{k}' on {_record_label(b_rec)}.",
                        )
                    )
                    if ov is not None:
                        merged_inner[k] = ov

            next_ticket = max(b_rec.ticket, o_rec.ticket, t_rec.ticket) + 1
            merged_outer = dict(o_rec.outer)
            merged_outer["ticket"] = next_ticket
            out_records.append(
                LogRecord(
                    line_no=line_no,
                    record_type=o_rec.record_type,
                    record_id=rec_id,
                    ticket=next_ticket,
                    outer=merged_outer,
                    inner=merged_inner,
                    source_file=rel_path,
                )
            )
            line_no += 1
            if not rec_had_conflict:
                auto_merged_count += 1

        merged_files[rel_path] = out_records

    return MergeResult(
        clean=(len(conflicts) == 0),
        merged_files=merged_files,
        auto_merged_count=auto_merged_count,
        conflicts=conflicts,
        summary={
            "files_merged": len(merged_files),
            "records_added": added_count,
            "records_removed": removed_count,
            "auto_merged_operations": auto_merged_count,
            "conflicts": len(conflicts),
        },
    )


def _with_line(rec: LogRecord, line_no: int) -> LogRecord:
    return LogRecord(
        line_no=line_no,
        record_type=rec.record_type,
        record_id=rec.record_id,
        ticket=rec.ticket,
        outer=dict(rec.outer),
        inner=dict(rec.inner),
        source_file=rec.source_file,
    )


def write_merged_project(
    base_dir: str | Path,
    merge_result: MergeResult,
    output_dir: str | Path,
) -> Path:
    """Write a complete merged .eprj3 folder to output_dir using base_dir for metadata/config."""
    src = Path(base_dir).resolve()
    dst = Path(output_dir).resolve()
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)
    for rel_path, records in merge_result.merged_files.items():
        write_log_records(dst / rel_path, records)
    return dst
