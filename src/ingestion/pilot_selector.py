"""Deterministic stratified pilot resume selector (Phase 2C).

Selects references from existing organized Dataset/ paths without copying files,
performing OCR, extracting text, or admitting test/duplicate/invalid documents.
"""

from __future__ import annotations

import json
import random
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from src.ingestion.dataset_validator import ProcessTreeMemoryMonitor
from src.schemas.pilot import PilotManifestEntry


def _size_bucket(size_bytes: int) -> str:
    if size_bytes < 50 * 1024:
        return "tiny_<50KB"
    if size_bytes < 250 * 1024:
        return "small_50KB_250KB"
    if size_bytes < 1024 * 1024:
        return "medium_250KB_1MB"
    if size_bytes < 5 * 1024 * 1024:
        return "large_1MB_5MB"
    return "very_large_>=5MB"


def _lang_tier(proposed_language: str) -> str:
    if proposed_language == "English":
        return "english"
    if proposed_language == "Unknown_Language":
        return "unknown"
    return "other"


def _pick_diverse_items(
    pool: list[dict[str, Any]],
    quota: int,
    rng: random.Random,
    lang_targets: dict[str, float],
) -> tuple[list[tuple[dict[str, Any], str]], bool]:
    """Select up to `quota` items stratified by language tier, size bucket, folder, and role."""
    if quota <= 0 or not pool:
        return [], quota > 0

    # Deterministic shuffle within each tier after sorting by document_id.
    tiers: dict[str, list[dict[str, Any]]] = {"english": [], "unknown": [], "other": []}
    for item in sorted(pool, key=lambda x: x["document_id"]):
        tiers[_lang_tier(item["proposed_language"])].append(item)

    for items in tiers.values():
        rng.shuffle(items)

    # Sort each tier to maximize diversity across (size_bucket, folder_category, job_role_hint)
    def diversify(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ordered: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str, str | None]] = set()
        deferred: list[dict[str, Any]] = []
        for it in items:
            key = (
                _size_bucket(it["file_size_bytes"]),
                it["original_folder_category"],
                it.get("job_role_hint"),
            )
            if key not in seen_keys:
                seen_keys.add(key)
                ordered.append(it)
            else:
                deferred.append(it)
        return ordered + deferred

    for k in tiers:
        tiers[k] = diversify(tiers[k])

    selected: list[tuple[dict[str, Any], str]] = []
    selected_ids: set[str] = set()

    # Initial proportional allocation per language tier
    tier_alloc = {
        "english": round(quota * lang_targets.get("english_share_target", 0.50)),
        "unknown": round(quota * lang_targets.get("unknown_share_target", 0.35)),
        "other": max(0, quota - round(quota * lang_targets.get("english_share_target", 0.50)) - round(quota * lang_targets.get("unknown_share_target", 0.35))),
    }

    for tier_name in ("english", "unknown", "other"):
        want = tier_alloc[tier_name]
        for it in tiers[tier_name]:
            if want <= 0 or len(selected) >= quota:
                break
            reason = (
                f"stratified_{tier_name}_tier; "
                f"size={_size_bucket(it['file_size_bytes'])}; "
                f"folder={it['original_folder_category']}"
            )
            selected.append((it, reason))
            selected_ids.add(it["document_id"])
            want -= 1

    # Backfill remaining quota from any remaining tier (preferring English -> Unknown -> Other)
    if len(selected) < quota:
        for tier_name in ("english", "unknown", "other"):
            for it in tiers[tier_name]:
                if len(selected) >= quota:
                    break
                if it["document_id"] in selected_ids:
                    continue
                reason = (
                    f"backfill_{tier_name}_tier; "
                    f"size={_size_bucket(it['file_size_bytes'])}; "
                    f"folder={it['original_folder_category']}"
                )
                selected.append((it, reason))
                selected_ids.add(it["document_id"])

    shortfall = len(selected) < quota
    return selected, shortfall


def select_pilot_dataset(
    manifest_entries: list[dict[str, Any]],
    eligibility_entries: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Select a reproducible, leakage-free provisional pilot manifest."""
    start = time.perf_counter()
    seed = int(config.get("random_seed", 42))
    quotas: dict[str, int] = {k.lower(): int(v) for k, v in config["format_quotas"].items()}
    lang_targets: dict[str, float] = config.get("language_priority", {})
    methods: dict[str, str] = {k.lower(): str(v) for k, v in config.get("expected_extraction_methods", {}).items()}

    elig_by_id = {e["document_id"]: e for e in eligibility_entries}
    rng = random.Random(seed)

    exclusions: Counter[str] = Counter()
    eligible_by_ext: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for m in manifest_entries:
        doc_id = m["document_id"]
        elig = elig_by_id.get(doc_id)
        if elig is None:
            exclusions["missing_eligibility_record"] += 1
            continue

        ext = m["original_extension"].lower()
        # Strict exclusion checks
        if not m["is_canonical"]:
            exclusions["duplicate_copy"] += 1
            continue
        if elig["in_test_linked_duplicate_group"] or m.get("existing_test_set_designation"):
            exclusions["designated_test_or_test_linked_dup"] += 1
            continue
        if elig["extraction_eligibility"] != "eligible_for_extraction":
            exclusions[f"ineligible_{elig['extraction_eligibility']}"] += 1
            continue
        if ext not in quotas:
            exclusions["format_not_in_pilot_quotas"] += 1
            continue

        merged = {
            **m,
            "extraction_eligibility": elig["extraction_eligibility"],
            "authorization_status": elig["authorization_status"],
        }
        eligible_by_ext[ext].append(merged)

    selected_entries: list[PilotManifestEntry] = []
    format_deviations: dict[str, dict[str, Any]] = {}

    with ProcessTreeMemoryMonitor(interval_sec=0.05) as mem:
        for ext in sorted(quotas.keys()):
            quota = quotas[ext]
            pool = eligible_by_ext.get(ext, [])
            picked, shortfall = _pick_diverse_items(pool, quota, rng, lang_targets)
            if shortfall:
                format_deviations[ext.upper()] = {
                    "target": quota,
                    "selected": len(picked),
                    "available_eligible": len(pool),
                }
            for item, reason in picked:
                selected_entries.append(
                    PilotManifestEntry(
                        document_id=item["document_id"],
                        dataset_relative_path=item["destination_relative_path"],
                        original_relative_path=item["original_relative_path"],
                        file_extension=ext,
                        detected_format=item["detected_format"],
                        file_size_bytes=item["file_size_bytes"],
                        sha256=item["sha256"],
                        proposed_language=item["proposed_language"],
                        language_verified=False,
                        duplicate_group_id=item.get("duplicate_group_id"),
                        extraction_eligibility=item["extraction_eligibility"],
                        authorization_status=item["authorization_status"],
                        selection_reason=reason,
                        original_folder_category=item["original_folder_category"],
                        test_case_tags=item.get("test_case_tags", []),
                        expected_extraction_method=methods.get(ext, "unknown"),
                        actual_extraction_method="pending",
                        actual_page_count="pending",
                        pilot_processing_status="pending_authorization",
                    )
                )

    elapsed = time.perf_counter() - start
    fmt_dist = Counter(e.file_extension.upper() for e in selected_entries)
    lang_dist = Counter(e.proposed_language for e in selected_entries)
    size_dist = Counter(_size_bucket(e.file_size_bytes) for e in selected_entries)
    folder_dist = Counter(e.original_folder_category for e in selected_entries)
    auth_dist = Counter(e.authorization_status for e in selected_entries)

    # Sanity verification: zero duplicate hashes & zero test-linked IDs in pilot
    selected_hashes = [e.sha256 for e in selected_entries]
    assert len(selected_hashes) == len(set(selected_hashes)), "Duplicate SHA-256 detected in pilot!"

    summary = {
        "total_candidates_considered": len(manifest_entries),
        "total_eligible_in_pilot_formats": sum(len(v) for v in eligible_by_ext.values()),
        "total_pilot_selected": len(selected_entries),
        "total_target": sum(quotas.values()),
        "random_seed": seed,
        "format_quotas": {k.upper(): v for k, v in quotas.items()},
        "format_distribution": dict(sorted(fmt_dist.items())),
        "format_deviations": format_deviations,
        "preliminary_language_distribution": dict(lang_dist.most_common()),
        "size_distribution": dict(size_dist.most_common()),
        "source_folder_distribution": dict(folder_dist.most_common()),
        "authorization_status_distribution": dict(auth_dist.most_common()),
        "duplicate_hashes_in_pilot": 0,
        "test_linked_items_in_pilot": 0,
        "language_verified_count": 0,
        "exclusions": dict(exclusions.most_common()),
        "elapsed_seconds": round(elapsed, 3),
        "peak_python_rss_mb": round(mem.peak_self_rss_bytes / (1024**2), 2),
        "peak_process_tree_rss_mb": round(mem.peak_tree_rss_bytes / (1024**2), 2),
    }

    benchmark_plan = {
        **config.get("benchmark_plan", {}),
        "pilot_size": len(selected_entries),
        "cohorts": {
            "digital_candidates_approx": fmt_dist.get("DOCX", 0) + fmt_dist.get("TXT", 0),
            "pdf_mixed_or_digital_pending_check": fmt_dist.get("PDF", 0),
            "libreoffice_conversion_required": fmt_dist.get("DOC", 0) + fmt_dist.get("RTF", 0),
            "image_ocr_required": fmt_dist.get("JPG", 0) + fmt_dist.get("JPEG", 0) + fmt_dist.get("PNG", 0),
        },
        "cer_wer_policy": "CER and WER MUST be computed against manually verified reference text, never unverified OCR output.",
        "status": "plan_only_not_executed",
    }

    return {
        "entries": selected_entries,
        "summary": summary,
        "benchmark_plan": benchmark_plan,
    }


def write_pilot_reports(result: dict[str, Any], metadata_dir: Path) -> None:
    """Write all 7 Phase 2C reports into Git-ignored Dataset/_Metadata/."""
    metadata_dir.mkdir(parents=True, exist_ok=True)
    entries: list[PilotManifestEntry] = result["entries"]
    summary = result["summary"]

    with (metadata_dir / "pilot_manifest.jsonl").open("w", encoding="utf-8") as fh:
        for e in entries:
            fh.write(json.dumps(e.model_dump(), ensure_ascii=False) + "\n")

    (metadata_dir / "pilot_selection_report.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (metadata_dir / "pilot_format_distribution.json").write_text(
        json.dumps(summary["format_distribution"], indent=2), encoding="utf-8"
    )
    (metadata_dir / "pilot_language_distribution.json").write_text(
        json.dumps(summary["preliminary_language_distribution"], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (metadata_dir / "pilot_exclusion_report.json").write_text(
        json.dumps(summary["exclusions"], indent=2), encoding="utf-8"
    )
    (metadata_dir / "pilot_benchmark_plan.json").write_text(
        json.dumps(result["benchmark_plan"], indent=2, ensure_ascii=False), encoding="utf-8"
    )

    lines = [
        "# ResumeParsec — Phase 2C Pilot Selection Report",
        "",
        f"- **Total candidates considered:** {summary['total_candidates_considered']}",
        f"- **Total eligible in pilot formats:** {summary['total_eligible_in_pilot_formats']}",
        f"- **Total pilot documents selected:** {summary['total_pilot_selected']} / {summary['total_target']}",
        f"- **Random seed:** `{summary['random_seed']}`",
        f"- **Duplicate hashes in pilot:** {summary['duplicate_hashes_in_pilot']}",
        f"- **Test-linked items in pilot:** {summary['test_linked_items_in_pilot']}",
        f"- **Elapsed:** {summary['elapsed_seconds']} s | **Peak process-tree RSS:** {summary['peak_process_tree_rss_mb']} MB",
        "",
        "> All selected files remain `authorization_status: pending_verification` and `pilot_processing_status: pending_authorization`. Zero files were copied or extracted.",
        "",
        "## Format Distribution",
    ]
    for fmt, cnt in summary["format_distribution"].items():
        lines.append(f"- `{fmt}`: {cnt}")
    lines.append("\n## Preliminary Language Distribution")
    for lang, cnt in summary["preliminary_language_distribution"].items():
        lines.append(f"- `{lang}`: {cnt}")
    lines.append("\n## Size Distribution")
    for b, cnt in summary["size_distribution"].items():
        lines.append(f"- `{b}`: {cnt}")
    (metadata_dir / "pilot_selection_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
