"""Local, source-first review and immutable evaluation-set publication."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from hashlib import file_digest, sha256
from pathlib import Path
import sqlite3
from tempfile import gettempdir, NamedTemporaryFile
import os

from pydantic import TypeAdapter, ValidationError

from src.evaluation.fixtures.corpus import (
    PROJECT_ROOT, FixtureInventory, GenerationError, _approved_root, _member, _no_links, verify_corpus,
)
from src.evaluation.ground_truth.review_models import (
    PublishedReference, ReviewEvidence, ReviewNote, ReviewPublication, ReviewRevision,
    ReviewSelection, SourceBinding, review_bytes,
)
from src.evaluation.ground_truth.schemas import (
    AnnotationMetadata, AnnotationProvenance, Digest, GroundTruthDocument,
    GroundTruthDocumentReference, GroundTruthManifest, ManifestIntegrity, OpaqueId,
)
from src.evaluation.ground_truth.validation import validate_ground_truth

REVIEW_ROOT = PROJECT_ROOT / "reports" / "evaluation_reviews"
_ID = TypeAdapter(OpaqueId)
_DIGEST = TypeAdapter(Digest)
_NOTE = TypeAdapter(ReviewNote)
_EVIDENCE = TypeAdapter(tuple[ReviewEvidence, ...])
_SELECTION = TypeAdapter(tuple[ReviewSelection, ...])


class ReviewError(ValueError):
    """A categorical workflow error suitable for a local operational log."""


def _workspace_path(value: str | Path) -> Path:
    path = Path(value).absolute()
    temp = Path(gettempdir()).resolve()
    temporary = path != temp and path.is_relative_to(temp) and not path.is_relative_to(PROJECT_ROOT)
    review = path != REVIEW_ROOT and path.is_relative_to(REVIEW_ROOT)
    if (not (temporary or review) or ".." in path.parts or _ambiguous_path(path)
            or not _no_links(path) or path.resolve() != path):
        raise ReviewError("unsafe_workspace")
    return path


def _ambiguous_path(path: Path) -> bool:
    parts = path.parts[1:] if path.anchor else path.parts
    return path.is_reserved() or any(":" in part or part.endswith((".", " ")) for part in parts)


def _document(data) -> GroundTruthDocument:
    if validate_ground_truth(data, kind="document").status != "valid":
        raise ReviewError("invalid_reference")
    if isinstance(data, (str, bytes, bytearray)):
        return GroundTruthDocument.model_validate_json(data)
    return GroundTruthDocument.model_validate(data)


def _identity(document: GroundTruthDocument) -> tuple:
    return (document.evaluation_document_id, document.source_id, document.source_sha256,
            document.source_format, document.schema_version, document.created_at)


def open_disputes(history: tuple[ReviewRevision, ...]) -> frozenset[str]:
    active = set()
    for event in history:
        if event.action == "dispute":
            active.add(event.revision_id)
        elif event.action == "adjudicate":
            if event.resolves_dispute_id not in active:
                raise ReviewError("corrupt_history")
            active.remove(event.resolves_dispute_id)
    return frozenset(active)


def _text_units(document: GroundTruthDocument) -> set[tuple]:
    units = {("page_text", page.page_number, page.reference_text)
             for page in document.pages if page.reference_text.strip()}
    units.update(("block_text", block.page_number, block.block_id, block.reference_text)
                 for block in document.blocks)
    return units


def _review_units(document: GroundTruthDocument) -> set[tuple]:
    # Keep metadata separate so a transcription edit does not erase its provenance.
    units = {("language", document.language)}
    for page in document.pages:
        number = page.page_number
        units.update((
            ("page_text", number, page.reference_text),
            ("page_geometry", number, page.width, page.height, page.coordinate_frame),
            ("page_empty", number, page.intentionally_empty),
        ))
    for block in document.blocks:
        scope = (block.page_number, block.block_id)
        units.update((
            ("block_text", *scope, block.reference_text),
            ("block_geometry", *scope, block.bbox, block.coordinate_frame),
            ("block_order", *scope, block.reading_order),
            ("block_type", *scope, block.block_type),
        ))
    return units


def _adjudication_conflicts(history: tuple[ReviewRevision, ...], dispute_id: str,
                            proposed: GroundTruthDocument) -> set[str]:
    """Find contributors to the challenged and effective references from the ledger."""
    authors = {}
    alternatives = {}
    introduced = {}
    responsible = None
    conflicts = set()
    previous_units = set()
    for event in history:
        units = _review_units(event.reference)
        if event.action == "dispute":
            actor = event.actor_id.casefold()
            if event.revision_id == dispute_id:
                # A dispute snapshots the challenged content before its own draft metadata.
                conflicts = {actor}.union(*authors.values())
                for unit in units:
                    conflicts.update(introduced.get(unit, ()))
                if responsible is not None:
                    conflicts.add(responsible)
            if event.alternative is not None:
                for unit in _review_units(event.alternative) - units:
                    alternatives.setdefault(unit, set()).add(actor)
        elif event.action in {"annotate", "adjudicate"}:
            responsible = event.actor_id.casefold()
            authors = {unit: actors for unit, actors in authors.items() if unit in units}
            for unit in _text_units(event.reference):
                authors.setdefault(unit, set()).add(responsible)
            # Carry forward contributors whose alternative content entered the reference.
            for unit in units - previous_units:
                contributors = introduced.setdefault(unit, set())
                proposers = alternatives.get(unit, ())
                contributors.update(proposers)
                if event.action == "annotate" or not proposers:
                    contributors.add(responsible)
        previous_units = units

    # An unchanged decision still adopts the effective reference. A prior decision
    # that contributed no matching unit does not itself disqualify its reviewer.
    for unit in _review_units(proposed):
        conflicts.update(introduced.get(unit, ()))
        if unit not in previous_units:
            conflicts.update(alternatives.get(unit, ()))
    return conflicts


def _check_evidence(document: GroundTruthDocument, evidence: tuple[ReviewEvidence, ...], *, full: bool) -> None:
    pages = {page.page_number for page in document.pages}
    blocks = {block.block_id: block.page_number for block in document.blocks}
    cited = set()
    for item in evidence:
        page = item.page_number
        if item.block_id is not None:
            block_page = blocks.get(item.block_id)
            if block_page is None or (page is not None and page != block_page):
                raise ReviewError("invalid_evidence_scope")
            page = block_page
        if page is not None:
            if page not in pages:
                raise ReviewError("invalid_evidence_scope")
            if item.block_id is None:
                cited.add(page)
    if not evidence or (full and cited != pages):
        raise ReviewError("incomplete_source_review")


def _draft(document: GroundTruthDocument, actor: str) -> GroundTruthDocument:
    annotation = AnnotationMetadata(
        status="draft", annotator_id=actor, provenance=AnnotationProvenance(
            method="manual_review", reference_id=document.evaluation_document_id,
        ),
    )
    return GroundTruthDocument.model_validate(document.model_dump() | {"annotation": annotation})


def _publication(publication_id: str, revisions: tuple[ReviewRevision, ...]) -> ReviewPublication:
    entries, links = [], []
    for event in revisions:
        reference = event.reference
        raw = review_bytes(reference)
        links.append(GroundTruthDocumentReference(
            evaluation_document_id=reference.evaluation_document_id, source_id=reference.source_id,
            source_sha256=reference.source_sha256, reference_sha256=sha256(raw).hexdigest(),
            annotation_status="verified",
        ))
        entries.append(PublishedReference(
            revision_id=event.revision_id, reviewed_revision_id=event.parent_revision_id,
            source_binding=event.binding, reference_json=raw.decode("utf-8"),
        ))
    manifest = GroundTruthManifest(
        dataset_id=publication_id, schema_version="1",
        created_at=max(event.reference.last_verified_at for event in revisions),
        documents=tuple(links), integrity=ManifestIntegrity(document_count=len(links)),
    )
    if validate_ground_truth(manifest, kind="manifest").status != "valid":
        raise ReviewError("invalid_publication")
    return ReviewPublication(manifest=manifest, references=tuple(entries))


class ReviewStore:
    """One local SQLite ledger for revisions and publish-once snapshots."""

    def __init__(self, workspace: str | Path, fixture_root: str | Path):
        try:
            self.workspace = _workspace_path(workspace)
            self.fixture_root = _approved_root(fixture_root)
            if (self.workspace.is_relative_to(self.fixture_root)
                    or self.fixture_root.is_relative_to(self.workspace)):
                raise ReviewError("unsafe_workspace")
            self.workspace.mkdir(parents=True, exist_ok=True)
        except (GenerationError, OSError, ValueError) as exc:
            if isinstance(exc, ReviewError):
                raise
            raise ReviewError("unsafe_workspace_or_fixture_root") from None
        self.database = self.workspace / "review.sqlite3"
        self._validated_manifest = None
        with self._transaction(write=True) as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == 1:
                return
            if version != 0 or connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                raise ReviewError("unsupported_workspace")
            connection.execute("""
                CREATE TABLE revisions (sequence INTEGER PRIMARY KEY, document_id TEXT NOT NULL,
                    revision_id TEXT UNIQUE NOT NULL, payload BLOB NOT NULL)
            """)
            connection.execute("CREATE INDEX revision_history ON revisions(document_id, sequence)")
            connection.execute("""
                CREATE TABLE publications (publication_id TEXT PRIMARY KEY,
                    digest TEXT NOT NULL, payload BLOB NOT NULL)
            """)
            connection.execute("PRAGMA user_version = 1")

    @contextmanager
    def _transaction(self, *, write=False):
        try:
            sidecars = (self.database.with_name(self.database.name + suffix)
                        for suffix in ("-journal", "-wal", "-shm"))
            if not all(_no_links(path) for path in (self.database, *sidecars)):
                raise ReviewError("unsafe_workspace")
            with closing(sqlite3.connect(self.database, isolation_level=None)) as connection:
                connection.execute("PRAGMA synchronous = FULL")
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                with connection:
                    yield connection
        except ValidationError:
            raise ReviewError("invalid_request_or_artifact") from None
        except (sqlite3.Error, OSError):
            raise ReviewError("review_storage_error") from None

    def _manifest_bytes(self) -> bytes:
        path = self.fixture_root / "manifest.json"
        if not _no_links(path):
            raise ReviewError("unsafe_source")
        try:
            return path.read_bytes()
        except OSError:
            raise ReviewError("source_unavailable") from None

    def _source(self, event: ReviewRevision) -> Path:
        if sha256(self._manifest_bytes()).hexdigest() != event.binding.manifest_sha256:
            raise ReviewError("fixture_manifest_changed")
        try:
            source = _member(self.fixture_root, event.binding.source_path)
            draft = _member(self.fixture_root, event.binding.draft_path)
            with source.open("rb") as stream:
                digest = file_digest(stream, "sha256").hexdigest()
            with draft.open("rb") as stream:
                draft_digest = file_digest(stream, "sha256").hexdigest()
        except (GenerationError, OSError):
            raise ReviewError("source_unavailable") from None
        if digest != event.reference.source_sha256:
            raise ReviewError("source_digest_mismatch")
        if draft_digest != event.binding.draft_sha256:
            raise ReviewError("draft_digest_mismatch")
        return source

    @staticmethod
    def _history(connection, doc_id: str) -> tuple[ReviewRevision, ...]:
        rows = connection.execute(
            "SELECT revision_id, payload FROM revisions WHERE document_id = ? ORDER BY sequence", (doc_id,),
        )
        history = []
        for key, raw in rows:
            if not isinstance(raw, bytes) or sha256(raw).hexdigest() != key:
                raise ReviewError("corrupt_history")
            event = ReviewRevision.model_validate_json(raw)
            previous = history[-1] if history else None
            if (event.revision_id != key or event.reference.evaluation_document_id != doc_id
                    or event.parent_revision_id != (previous.revision_id if previous else None)
                    or (previous is None) != (event.action == "intake")
                    or (previous and (_identity(previous.reference) != _identity(event.reference)
                                      or previous.binding != event.binding
                                      or previous.recorded_at > event.recorded_at))):
                raise ReviewError("corrupt_history")
            history.append(event)
        if not history:
            raise ReviewError("missing_reference")
        result = tuple(history)
        open_disputes(result)
        return result

    @staticmethod
    def _insert(connection, event: ReviewRevision) -> None:
        connection.execute("INSERT INTO revisions (document_id, revision_id, payload) VALUES (?, ?, ?)",
                           (event.reference.evaluation_document_id, event.revision_id, review_bytes(event)))

    def intake(self, fixture_id: str) -> ReviewRevision:
        """Enroll a generator-authored draft from an integrity-checked v2 fixture corpus."""
        with self._transaction(write=True) as connection:
            fixture_id = _ID.validate_python(fixture_id)
            raw = self._manifest_bytes()
            manifest_sha256 = sha256(raw).hexdigest()
            if manifest_sha256 != self._validated_manifest:
                if not verify_corpus(self.fixture_root).ok or self._manifest_bytes() != raw:
                    raise ReviewError("invalid_fixture_corpus")
                self._validated_manifest = manifest_sha256
            inventory = FixtureInventory.model_validate_json(raw)
            entry = next((item for item in inventory.fixtures if item.fixture_id == fixture_id), None)
            if entry is None:
                raise ReviewError("missing_fixture")
            link = next(item for item in inventory.ground_truth.documents if item.source_id == fixture_id)
            try:
                draft_bytes = _member(self.fixture_root, entry.reference_path).read_bytes()
            except GenerationError:
                raise ReviewError("unsafe_reference") from None
            if sha256(draft_bytes).hexdigest() != entry.reference_sha256:
                raise ReviewError("draft_digest_mismatch")
            draft = _document(draft_bytes)
            if (draft.annotation_status != "draft" or draft.source_id != fixture_id
                    or draft.evaluation_document_id != link.evaluation_document_id
                    or draft.source_format != entry.source_format or draft.source_sha256 != entry.source_sha256
                    or entry.reference_sha256 != link.reference_sha256 or len(draft.pages) != entry.page_count):
                raise ReviewError("reference_identity_mismatch")
            if connection.execute("SELECT 1 FROM revisions WHERE document_id = ?",
                                  (draft.evaluation_document_id,)).fetchone():
                raise ReviewError("already_enrolled")
            event = ReviewRevision(
                parent_revision_id=None, action="intake", actor_id=None,
                recorded_at=datetime.now(timezone.utc), reason="Enroll the generator-authored draft.",
                binding=SourceBinding(fixture_id=fixture_id, manifest_sha256=manifest_sha256,
                                      draft_sha256=entry.reference_sha256, source_path=entry.source_path,
                                      draft_path=entry.reference_path,
                                      page_count=entry.page_count, page_convention=entry.page_convention),
                reference=draft,
            )
            self._source(event)
            self._insert(connection, event)
            return event

    def history(self, doc_id: str) -> tuple[ReviewRevision, ...]:
        with self._transaction() as connection:
            return self._history(connection, _ID.validate_python(doc_id))

    def pending_disputes(self, doc_id: str) -> frozenset[str]:
        return open_disputes(self.history(doc_id))

    def input_json(self, relative_path: str) -> str:
        """Read an operator-supplied JSON file within this review workspace."""
        if "\x00" in os.fspath(relative_path):
            raise ReviewError("unsafe_review_input")
        relative = Path(relative_path)
        path = self.workspace / relative
        if (relative.anchor or ".." in relative.parts or _ambiguous_path(relative) or path.suffix.lower() != ".json"
                or path.resolve() != path or not _no_links(path)):
            raise ReviewError("unsafe_review_input")
        try:
            return path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            raise ReviewError("unreadable_review_input") from None

    def source_for(self, doc_id: str, expected_revision: str) -> Path:
        """Locate the checked synthetic source for a local human inspection."""
        with self._transaction() as connection:
            event = self._history(connection, _ID.validate_python(doc_id))[-1]
            if event.revision_id != expected_revision:
                raise ReviewError("stale_revision")
            return self._source(event)

    def record(self, action: str, doc_id: str, *, expected_revision: str, source_sha256: str,
               actor_id: str, reason: str, evidence, proposal=None, dispute_id: str | None = None) -> ReviewRevision:
        """Apply one explicitly attested annotation, disagreement, decision or verification."""
        with self._transaction(write=True) as connection:
            if action not in {"annotate", "dispute", "adjudicate", "verify"}:
                raise ReviewError("invalid_action")
            actor_id = _ID.validate_python(actor_id)
            evidence = _EVIDENCE.validate_python(evidence)
            reason = _NOTE.validate_python(reason)
            history = self._history(connection, _ID.validate_python(doc_id))
            head = history[-1]
            if head.revision_id != _DIGEST.validate_python(expected_revision):
                raise ReviewError("stale_revision")
            current = head.reference
            if current.source_sha256 != _DIGEST.validate_python(source_sha256):
                raise ReviewError("source_digest_mismatch")
            self._source(head)
            active = open_disputes(history)
            if action in {"annotate", "verify"} and active:
                raise ReviewError("unresolved_disputes")
            if ((action == "adjudicate") != (dispute_id is not None)
                    or (action == "verify" and proposal is not None)):
                raise ReviewError("invalid_action_payload")
            if action == "adjudicate" and dispute_id not in active:
                raise ReviewError("missing_dispute")

            proposed = _document(proposal) if proposal is not None else current
            if (_identity(proposed) != _identity(current)
                    or (proposal is not None and proposed.annotation_status != "draft")):
                raise ReviewError("reference_identity_or_state_mismatch")
            if len(proposed.pages) != head.binding.page_count:
                raise ReviewError("source_page_count_mismatch")
            if action == "adjudicate" and actor_id.casefold() in _adjudication_conflicts(
                history, dispute_id, proposed,
            ):
                raise ReviewError("adjudicator_not_independent")
            _check_evidence(current if action == "dispute" else proposed, evidence, full=action != "dispute")
            now = datetime.now(timezone.utc)
            if now < head.recorded_at:
                raise ReviewError("invalid_review_time")

            if action == "verify":
                if current.annotation_status != "annotated":
                    raise ReviewError("invalid_annotation_transition")
                contributors = {event.actor_id.casefold() for event in history
                                if event.action in {"annotate", "dispute", "adjudicate"}}
                contributors.add(current.annotator_id.casefold())
                if actor_id.casefold() in contributors:
                    raise ReviewError("verifier_not_independent")
                annotation = AnnotationMetadata.model_validate(current.annotation.model_dump() | {
                    "status": "verified", "verifier_id": actor_id, "verified_at": now,
                })
                reference = current.transition_annotation(annotation)
            else:
                reference = _draft(current if action == "dispute" else proposed, actor_id)
                if action == "annotate" or (action == "adjudicate" and len(active) == 1):
                    annotation = AnnotationMetadata.model_validate(reference.annotation.model_dump() | {
                        "status": "annotated", "annotated_at": now,
                    })
                    reference = reference.transition_annotation(annotation)
            event = ReviewRevision(
                parent_revision_id=head.revision_id, action=action, actor_id=actor_id,
                recorded_at=now, reason=reason, binding=head.binding, reference=reference, evidence=evidence,
                alternative=proposed if action == "dispute" and proposal is not None else None,
                resolves_dispute_id=dispute_id,
            )
            self._insert(connection, event)
            return event

    def publish(self, publication_id: str, selection) -> ReviewPublication:
        """Snapshot an explicit selection of current verified revisions in one transaction."""
        with self._transaction(write=True) as connection:
            publication_id = _ID.validate_python(publication_id)
            selected = _SELECTION.validate_python(selection)
            if not selected:
                raise ReviewError("empty_publication")
            if len({item.document_id for item in selected}) != len(selected):
                raise ReviewError("duplicate_reference")
            revisions = []
            for item in sorted(selected, key=lambda item: item.document_id):
                history = self._history(connection, item.document_id)
                event = history[-1]
                if event.revision_id != item.revision_id:
                    raise ReviewError("stale_revision")
                if open_disputes(history):
                    raise ReviewError("unresolved_disputes")
                if event.action != "verify" or event.reference.annotation_status != "verified":
                    raise ReviewError("unverified_reference")
                self._source(event)
                revisions.append(event)
            if len({event.reference.source_id for event in revisions}) != len(revisions):
                raise ReviewError("duplicate_source")
            bundle = _publication(publication_id, tuple(revisions))
            raw = review_bytes(bundle)
            existing = connection.execute("SELECT digest, payload FROM publications WHERE publication_id = ?",
                                          (publication_id,)).fetchone()
            entry = (sha256(raw).hexdigest(), raw)
            if existing is not None and existing != entry:
                raise ReviewError("publication_exists")
            if existing is None:
                connection.execute("INSERT INTO publications VALUES (?, ?, ?)", (publication_id, *entry))
            return bundle

    def read_publication(self, publication_id: str) -> ReviewPublication:
        """Recheck a historical snapshot against the exact revisions it published."""
        with self._transaction() as connection:
            publication_id = _ID.validate_python(publication_id)
            row = connection.execute("SELECT digest, payload FROM publications WHERE publication_id = ?",
                                     (publication_id,)).fetchone()
            if row is None:
                raise ReviewError("missing_publication")
            digest, raw = row
            if not isinstance(raw, bytes) or sha256(raw).hexdigest() != digest:
                raise ReviewError("corrupt_publication")
            bundle = ReviewPublication.model_validate_json(raw)
            if not bundle.references or len(bundle.manifest.documents) != len(bundle.references):
                raise ReviewError("corrupt_publication")
            revisions = []
            for link, item in zip(bundle.manifest.documents, bundle.references, strict=True):
                history = self._history(connection, link.evaluation_document_id)
                event = next((event for event in history if event.revision_id == item.revision_id), None)
                if event is None or event.action != "verify":
                    raise ReviewError("corrupt_publication")
                revisions.append(event)
            if review_bytes(_publication(publication_id, tuple(revisions))) != raw:
                raise ReviewError("corrupt_publication")
            return bundle

    def export_publication(self, publication_id: str) -> Path:
        """Export validated snapshot bytes atomically without replacing an existing name."""
        raw = review_bytes(self.read_publication(publication_id))
        directory = self.workspace / "publications"
        path = directory / f"set-{publication_id}.json"
        if not _no_links(path):
            raise ReviewError("unsafe_workspace")
        temp = None
        try:
            directory.mkdir(exist_ok=True)
            with NamedTemporaryFile(dir=directory, prefix=".snapshot-", delete=False) as stream:
                temp = Path(stream.name)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                if os.name == "nt":
                    os.rename(temp, path)  # Windows rename refuses an existing target.
                else:
                    os.link(temp, path)  # POSIX rename would replace the target.
            except FileExistsError:
                if not _no_links(path) or path.read_bytes() != raw:
                    raise ReviewError("export_exists") from None
        except OSError:
            raise ReviewError("publication_export_error") from None
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        return path
