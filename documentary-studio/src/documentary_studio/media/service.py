"""Media Discovery & Library (spec §8): search, rank, review, license-gate, download and import media.

Rules enforced here (not in the UI):
* RED licenses (unknown, non-commercial, no-derivatives) are never suggested and can never be approved.
* AMBER licenses need an explicit acknowledgement of their conditions before approval.
* Nothing is downloaded before approval; downloads are resumable and their state is persisted.
* Rejected candidates are remembered per scene and never suggested again for that scene.
* A scene without relevant results is flagged NEEDS_ATTENTION instead of being filled with unrelated media.
* Local files are copied into the project, never moved; originals are untouched.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from documentary_studio.ai.base import ChatMessage, LLMProvider, LLMRequest
from documentary_studio.ai.secrets import SecretStore
from documentary_studio.config import SettingsStore
from documentary_studio.core.errors import DocumentaryStudioError, ValidationError
from documentary_studio.core.ids import utcnow
from documentary_studio.db.enums import Approval, SceneStatus
from documentary_studio.db.project_models import MediaAsset, MediaLicense, Scene, SceneMedia, Script
from documentary_studio.media import probe as mprobe
from documentary_studio.media.discovery import MIN_RELEVANCE, SceneSearchInput, build_queries, rank
from documentary_studio.media.download import DownloadCancelled, download_file
from documentary_studio.media.licenses import LicenseInfo, attribution_text, from_creative_commons, known
from documentary_studio.media.providers import ALL_PROVIDERS, MediaCandidate, MediaProvider, MediaQuery
from documentary_studio.projects.folders import ProjectLayout
from documentary_studio.projects.service import ProjectHandle, ProjectService
from documentary_studio.research.http import FetchError, HttpClient

log = logging.getLogger(__name__)

IMAGE_SECONDS = 5.0  # screen time an approved still image typically covers (with a slow pan/zoom)
LOCAL_LICENSE_CHOICES = ["own", "pd", "cc0", "cc-by-4.0", "cc-by-sa-4.0", "pexels", "pixabay", "unknown"]
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mts", ".m2ts", ".ogv", ".mpg", ".mpeg"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}


class LicenseAcknowledgementRequired(ValidationError):
    """Raised when approving an AMBER asset without acknowledging its conditions."""

    def __init__(self, license_: LicenseInfo) -> None:
        super().__init__(f"{license_.name}: {license_.notes}")
        self.license = license_


# ----------------------------------------------------------------------------------------------- DTOs


def clean_api_key(key: str | None) -> str | None:
    """Tidy a pasted key: surrounding spaces/quotes and a copied "Authorization:"/"Bearer" prefix are removed."""
    if not key:
        return None
    k = key.strip().strip("\"'").strip()
    k = re.sub(r"^(authorization\s*:\s*)?(bearer\s+)?", "", k, flags=re.IGNORECASE).strip()
    return k or None


class ProviderStatus(BaseModel):
    name: str
    display_name: str
    enabled: bool
    needs_key: bool
    has_key: bool
    key_help: str
    terms_note: str

    @property
    def usable(self) -> bool:
        return self.enabled and (not self.needs_key or self.has_key)


class AssetDTO(BaseModel):
    id: str
    kind: str
    origin: str
    provider: str | None
    provider_name: str
    title: str
    description: str
    creator: str | None
    creator_url: str | None
    page_url: str | None
    preview_url: str | None
    license: LicenseInfo
    license_acknowledged: bool
    attribution: str
    width: int | None
    height: int | None
    duration_s: float | None
    file_format: str | None
    local_path: str | None  # absolute
    thumbnail: str | None  # absolute
    download_status: str
    download_error: str | None
    file_size: int | None
    approval: str  # asset-level: approved if approved for any scene
    # scene-specific (when listed for a scene)
    scene_id: str | None = None
    link_approval: str | None = None
    relevance: float | None = None
    rank: int | None = None
    query_used: str | None = None
    pinned: bool = False


class SceneCoverage(BaseModel):
    scene_id: str
    stable_key: str
    order_index: int
    title: str
    status: str
    est_duration_s: float
    candidates: int
    approved: int
    rejected: int
    covered_s: float
    needs_attention: bool

    @property
    def fraction(self) -> float:
        if self.est_duration_s <= 0:
            return 1.0 if self.approved else 0.0
        return min(1.0, self.covered_s / self.est_duration_s)


class DiscoveryReport(BaseModel):
    scene_id: str
    stable_key: str
    queries: list[str]
    providers: list[str]
    found: int
    added: int
    kept_reviewed: int
    excluded_license: int
    duplicates: int
    below_relevance: int
    errors: list[str]
    needs_attention: bool
    used_ai_queries: bool = False
    filtered_out: int = 0  # results that did not match the user's media filter
    filter_text: str = ""


_AI_QUERY_SCHEMA = {
    "type": "object",
    "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
    "required": ["queries"],
    "additionalProperties": False,
}

_AI_QUERY_SYSTEM = """You write search phrases for stock-footage and archive libraries (Pexels, Pixabay,
Wikimedia Commons, NASA, Internet Archive) for one scene of a documentary.
Return 3-5 short ENGLISH search phrases (2-4 words each) describing concrete things that can be filmed or
photographed and that match the scene: subjects, places, objects, actions. Use proper names only if archive
footage of them plausibly exists. No abstract concepts, no full sentences."""


def _slug(text: str, n: int = 40) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")
    return s[:n].strip("_") or "media"


# ----------------------------------------------------------------------------------------------- service


class MediaService:
    def __init__(
        self,
        projects: ProjectService,
        http_factory: Callable[[], HttpClient],
        secrets: SecretStore,
        settings: SettingsStore,
        tools: Callable[[], tuple[Path | None, Path | None]],
    ) -> None:
        self.projects = projects
        self.http_factory = http_factory
        self.secrets = secrets
        self.settings = settings
        self.tools = tools  # -> (ffmpeg, ffprobe)
        self._downloads: dict[str, threading.Event] = {}
        self._dl_lock = threading.Lock()

    # ------------------------------------------------------------------ providers

    @staticmethod
    def _key_name(provider: str) -> str:
        return f"media-{provider}"

    def provider_status(self) -> list[ProviderStatus]:
        flags = self.settings.settings.media_providers
        out = []
        for name, cls in ALL_PROVIDERS.items():
            has_key = bool(self.secrets.get(self._key_name(name))) if cls.needs_key else False
            out.append(
                ProviderStatus(
                    name=name,
                    display_name=cls.display_name,
                    enabled=flags.get(name, True),
                    needs_key=cls.needs_key,
                    has_key=has_key,
                    key_help=cls.key_help,
                    terms_note=cls.terms_note,
                )
            )
        return out

    def set_provider_enabled(self, name: str, enabled: bool) -> None:
        if name not in ALL_PROVIDERS:
            raise ValidationError(f"Unknown media provider '{name}'.")
        flags = dict(self.settings.settings.media_providers)
        flags[name] = enabled
        self.settings.update(media_providers=flags)

    def set_provider_key(self, name: str, key: str | None) -> None:
        """Store (or with an empty value remove) a provider API key in the OS keyring."""
        if name not in ALL_PROVIDERS or not ALL_PROVIDERS[name].needs_key:
            raise ValidationError(f"{name} does not use an API key.")
        key = clean_api_key(key)
        if key:
            self.secrets.set(self._key_name(name), key)
        else:
            self.secrets.delete(self._key_name(name))

    def test_provider(self, name: str, key: str | None = None) -> str:
        """Run one tiny search to check that a source answers and accepts the key. Returns a short message.

        ``key`` tests a key before it is saved; without it the stored key is used. Raises ValidationError with
        the reason (refused key, rate limit, no connection).
        """
        cls = ALL_PROVIDERS.get(name)
        if cls is None:
            raise ValidationError(f"Unknown media provider '{name}'.")
        if cls.needs_key:
            key = clean_api_key(key) or self.secrets.get(self._key_name(name))
            if not key:
                raise ValidationError(f"Paste your {cls.display_name} API key first.")
        kind = "image" if "image" in cls.kinds else cls.kinds[0]
        http = self.http_factory()
        try:
            found = cls(http, key).search(MediaQuery(text="mountain", kind=kind, per_page=3))
        except FetchError as exc:
            msg = str(exc).replace("Check the API key in Settings.", "").strip()
            if cls.needs_key:
                msg += " Check that the whole key was copied."
            raise ValidationError(f"{cls.display_name} test failed: {msg}") from exc
        finally:
            http.close()
        return f"{cls.display_name} works ({len(found)} test result(s) for 'mountain')."

    def _providers(self, http: HttpClient) -> list[MediaProvider]:
        out = []
        for st in self.provider_status():
            if not st.usable:
                continue
            key = self.secrets.get(self._key_name(st.name)) if st.needs_key else None
            out.append(ALL_PROVIDERS[st.name](http, key))
        return out

    def _provider(self, http: HttpClient, name: str) -> MediaProvider:
        cls = ALL_PROVIDERS[name]
        key = self.secrets.get(self._key_name(name)) if cls.needs_key else None
        return cls(http, key)

    # ------------------------------------------------------------------ queries

    def list_assets(
        self,
        project_id: str,
        scene_id: str | None = None,
        approval: Literal["all", "candidate", "approved", "rejected"] = "all",
    ) -> list[AssetDTO]:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            if scene_id:
                q = select(SceneMedia).where(SceneMedia.scene_id == scene_id)
                if approval != "all":
                    q = q.where(SceneMedia.approval == approval)
                links = s.scalars(q.order_by(SceneMedia.approval != Approval.APPROVED, SceneMedia.rank)).all()
                return [self._dto(h.layout, ln.asset, ln) for ln in links]
            q = select(MediaAsset)
            if approval != "all":
                q = q.where(MediaAsset.approval == approval)
            return [self._dto(h.layout, a) for a in s.scalars(q.order_by(MediaAsset.created_at.desc())).all()]

    def get_asset(self, project_id: str, asset_id: str, scene_id: str | None = None) -> AssetDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            a = self._asset(s, asset_id)
            link = s.get(SceneMedia, (scene_id, asset_id)) if scene_id else None
            return self._dto(h.layout, a, link)

    def coverage(self, project_id: str) -> list[SceneCoverage]:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            script = s.scalar(select(Script).where(Script.is_current.is_(True)).order_by(Script.version.desc()))
            if script is None:
                return []
            scenes = s.scalars(
                select(Scene).where(Scene.script_id == script.id, Scene.archived.is_(False)).order_by(Scene.order_index)
            ).all()
            return [self._coverage(s, sc) for sc in scenes]

    @staticmethod
    def _coverage(s: Session, sc: Scene) -> SceneCoverage:
        links = s.scalars(select(SceneMedia).where(SceneMedia.scene_id == sc.id)).all()
        covered = 0.0
        n = {Approval.CANDIDATE: 0, Approval.APPROVED: 0, Approval.REJECTED: 0}
        for ln in links:
            n[Approval(ln.approval)] += 1
            if ln.approval == Approval.APPROVED:
                a = ln.asset
                if a.kind == "video":
                    covered += (a.duration_us or 0) / 1e6 or IMAGE_SECONDS
                elif a.kind in ("image", "graphic"):
                    covered += IMAGE_SECONDS
        return SceneCoverage(
            scene_id=sc.id,
            stable_key=sc.stable_key,
            order_index=sc.order_index,
            title=sc.title,
            status=sc.status,
            est_duration_s=(sc.est_duration_us or 0) / 1e6,
            candidates=n[Approval.CANDIDATE],
            approved=n[Approval.APPROVED],
            rejected=n[Approval.REJECTED],
            covered_s=covered,
            needs_attention=sc.status == SceneStatus.NEEDS_ATTENTION,
        )

    def credits(self, project_id: str) -> str:
        """Attribution lines for every approved asset, in scene order (for the video description)."""
        h = self.projects.open_project(project_id)
        with h.session() as s:
            rows = s.execute(
                select(MediaAsset, Scene.order_index)
                .join(SceneMedia, SceneMedia.asset_id == MediaAsset.id)
                .join(Scene, Scene.id == SceneMedia.scene_id)
                .where(SceneMedia.approval == Approval.APPROVED, MediaAsset.origin != "local")
                .order_by(Scene.order_index)
            ).all()
            seen: set[str] = set()
            lines = []
            for a, _ in rows:
                if a.id not in seen and a.attribution_text:
                    seen.add(a.id)
                    lines.append(a.attribution_text)
            return "\n".join(lines)

    # ------------------------------------------------------------------ discovery

    def discover_for_scene(
        self,
        project_id: str,
        scene_id: str,
        ai: LLMProvider | None = None,
        cancel: threading.Event | None = None,
    ) -> DiscoveryReport:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            sc = s.get(Scene, scene_id)
            if sc is None:
                raise ValidationError("Scene not found.")
            inp = SceneSearchInput(
                title=sc.title,
                narration=sc.narration_text,
                visual_description=sc.visual_description,
                keywords=json.loads(sc.search_keywords_json or "[]"),
                footage_types=json.loads(sc.footage_types_json or "[]"),
                target_duration_s=(sc.est_duration_us or 0) / 1e6,
            )
            stable_key = sc.stable_key
            reviewed = {
                (ln.asset.provider or "", ln.asset.provider_asset_id or ""): ln.approval
                for ln in sc.media_links
                if ln.approval != Approval.CANDIDATE or ln.pinned
            }
        if not (inp.narration.strip() or inp.visual_description.strip() or inp.keywords or inp.title.strip()):
            raise ValidationError("This scene has no narration, visual description or keywords to search for.")

        errors: list[str] = []
        extra: list[str] = []
        used_ai = False
        if ai is not None and ai.available and self.settings.settings.media_use_ai_queries:
            try:
                extra = self._ai_queries(ai, inp)
                used_ai = bool(extra)
            except DocumentaryStudioError as exc:
                errors.append(f"AI query suggestions unavailable: {exc}")
        plan = build_queries(inp, extra)
        flt = self.settings.settings.media_filter
        if flt.kind != "any":
            plan.kinds = [flt.kind]
        if not plan.queries:
            raise ValidationError("Could not derive any search terms from this scene. Add search keywords.")
        n_keep = max(1, self.settings.settings.media_results_per_scene)

        http = self.http_factory()
        try:
            providers = self._providers(http)
            if not providers:
                raise ValidationError("No media provider is enabled. Enable providers in Settings → Media sources.")
            results = self._search_all(providers, plan, errors, cancel)
            found_total = len(results)
            results = [
                c for c in results if flt.rejects(c.kind, c.width, c.height, c.duration_s, c.license.risk) is None
            ]
            filtered_out = found_total - len(results)
            ranked = rank(results, plan, inp.target_duration_s, exclude=set(reviewed))
            relevant = [r for r in ranked.ranked if r.relevance >= MIN_RELEVANCE]
            below = len(ranked.ranked) - len(relevant)
            pool = relevant[: n_keep * 2]
            thumbs = self._fetch_thumbs(http, h.layout, [r.candidate for r in pool], cancel)
        finally:
            http.close()

        # perceptual de-duplication on thumbnails (same clip re-uploaded to several sites)
        ffmpeg, _ = self.tools()
        hashes: list[str] = []
        kept = []
        dupes = 0
        for r in pool:
            th = thumbs.get(r.candidate.key)
            hsh = mprobe.dhash(ffmpeg, th) if (ffmpeg and th) else None
            if hsh and any(mprobe.hamming(hsh, o) <= 6 for o in hashes):
                dupes += 1
                if th:
                    th.unlink(missing_ok=True)
                continue
            if hsh:
                hashes.append(hsh)
            kept.append((r, th, hsh))
            if len(kept) >= n_keep:
                break
        for _r, th, _ in kept[n_keep:]:
            if th:
                th.unlink(missing_ok=True)

        with h.session() as s:
            sc = s.get(Scene, scene_id)
            # replace unreviewed, unpinned candidates
            for ln in list(sc.media_links):
                if ln.approval == Approval.CANDIDATE and not ln.pinned:
                    asset = ln.asset
                    s.delete(ln)
                    s.flush()
                    self._drop_orphan(s, h.layout, asset)
            added = 0
            for i, (r, th, hsh) in enumerate(kept):
                a = self._upsert_asset(s, h.layout, project_id, r.candidate, th, hsh)
                if s.get(SceneMedia, (scene_id, a.id)) is not None:
                    continue
                s.add(
                    SceneMedia(
                        scene_id=scene_id,
                        asset_id=a.id,
                        relevance=round(r.score, 4),
                        rank=i + 1,
                        query_used=", ".join(r.queries)[:500],
                        approval=Approval.CANDIDATE,
                    )
                )
                added += 1
            s.flush()
            has_approved = any(ln.approval == Approval.APPROVED for ln in sc.media_links)
            attention = added == 0 and not has_approved
            self._set_media_status(s, sc, attention)
        return DiscoveryReport(
            scene_id=scene_id,
            stable_key=stable_key,
            queries=plan.queries,
            providers=[p.display_name for p in providers],
            found=found_total,
            added=added,
            kept_reviewed=len(reviewed),
            excluded_license=ranked.excluded_red,
            duplicates=dupes,
            below_relevance=below,
            errors=errors,
            needs_attention=attention,
            used_ai_queries=used_ai,
            filtered_out=filtered_out,
            filter_text=flt.describe() if flt.active else "",
        )

    def _search_all(
        self, providers: list[MediaProvider], plan, errors: list[str], cancel: threading.Event | None
    ) -> list[MediaCandidate]:
        jobs = []
        for p in providers:
            for kind in plan.kinds:
                if kind not in p.kinds:
                    continue
                # primary kind gets all queries, secondary kind only the best two
                qs = plan.queries if kind == plan.kinds[0] else plan.queries[:2]
                for q in qs:
                    jobs.append((p, MediaQuery(text=q, kind=kind, per_page=8)))
        results: list[MediaCandidate] = []
        failed: dict[str, str] = {}

        def run(job):
            p, mq = job
            if cancel is not None and cancel.is_set():
                return []
            if p.name in failed:
                return []
            try:
                found = p.search(mq)
            except FetchError as exc:
                failed.setdefault(p.name, f"{p.display_name}: {exc}")
                return []
            except Exception as exc:  # a malformed response from one provider must not stop the others
                log.exception("Provider %s failed", p.name)
                failed.setdefault(p.name, f"{p.display_name}: unexpected response ({type(exc).__name__})")
                return []
            for c in found:
                c.query = mq.text
            return found

        with ThreadPoolExecutor(max_workers=4) as pool:
            for found in pool.map(run, jobs):
                results.extend(found)
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled()
        errors.extend(failed.values())
        if not results and failed and len(failed) == len(providers):
            raise FetchError("All media providers failed:\n" + "\n".join(failed.values()))
        return results

    def _ai_queries(self, ai: LLMProvider, inp: SceneSearchInput) -> list[str]:
        prompt = (
            f"SCENE TITLE: {inp.title}\nVISUALS: {inp.visual_description}\nKEYWORDS: {', '.join(inp.keywords)}\n"
            f"NARRATION:\n{inp.narration[:3000]}"
        )
        resp = ai.complete(
            LLMRequest(
                system=_AI_QUERY_SYSTEM,
                messages=[ChatMessage(role="user", content=prompt)],
                json_schema=_AI_QUERY_SCHEMA,
                max_tokens=2000,
                effort="low",
                purpose="media_queries",
            )
        )
        data = resp.data if isinstance(resp.data, dict) else {}
        return [q.strip() for q in data.get("queries", []) if isinstance(q, str) and 2 <= len(q.strip()) <= 60][:5]

    def _fetch_thumbs(
        self, http: HttpClient, layout: ProjectLayout, cands: list[MediaCandidate], cancel
    ) -> dict[tuple[str, str], Path]:
        folder = layout.data_dir / "cache" / "thumbs"
        folder.mkdir(parents=True, exist_ok=True)

        def one(c: MediaCandidate):
            if not c.thumbnail_url or (cancel is not None and cancel.is_set()):
                return c.key, None
            dest = folder / f"{c.provider}_{_slug(c.provider_asset_id, 80)}.jpg"
            if dest.is_file() and dest.stat().st_size > 0:
                return c.key, dest
            try:
                dest.write_bytes(http.get_bytes(c.thumbnail_url, max_bytes=3 * 1024 * 1024))
                return c.key, dest
            except (FetchError, OSError) as exc:
                log.info("Thumbnail for %s/%s failed: %s", c.provider, c.provider_asset_id, exc)
                return c.key, None

        with ThreadPoolExecutor(max_workers=6) as pool:
            return {k: v for k, v in pool.map(one, cands) if v is not None}

    def _upsert_asset(
        self,
        s: Session,
        layout: ProjectLayout,
        project_id: str,
        c: MediaCandidate,
        thumb: Path | None,
        hsh: str | None,
    ) -> MediaAsset:
        a = s.scalar(
            select(MediaAsset).where(
                MediaAsset.provider == c.provider, MediaAsset.provider_asset_id == c.provider_asset_id
            )
        )
        if a is not None:
            if thumb and not a.thumbnail_path:
                a.thumbnail_path = layout.relative(thumb)
            return a
        lic = self._license_row(s, c.license)
        provider_name = ALL_PROVIDERS[c.provider].display_name
        a = MediaAsset(
            project_id=project_id,
            kind=c.kind,
            origin="provider",
            provider=c.provider,
            provider_asset_id=c.provider_asset_id,
            original_url=c.download_url,
            page_url=c.page_url,
            preview_url=c.preview_url,
            creator=(c.creator or None) and c.creator[:300],
            creator_url=c.creator_url,
            license_id=lic.id,
            attribution_text=attribution_text(c.title, c.creator, provider_name, c.license, c.page_url),
            title=c.title[:1000],
            description=c.description,
            tags_json=json.dumps(c.tags[:30], ensure_ascii=False),
            duration_us=int(c.duration_s * 1e6) if c.duration_s else None,
            width=c.width,
            height=c.height,
            file_format=c.file_format,
            thumbnail_path=layout.relative(thumb) if thumb else None,
            phash=hsh,
            download_status="not_downloaded",
            approval=Approval.CANDIDATE,
        )
        s.add(a)
        s.flush()
        return a

    @staticmethod
    def _license_row(s: Session, info: LicenseInfo) -> MediaLicense:
        row = s.scalar(
            select(MediaLicense).where(
                MediaLicense.code == info.code, MediaLicense.notes == info.notes, MediaLicense.risk == info.risk
            )
        )
        if row is None:
            row = MediaLicense(
                code=info.code,
                name=info.name,
                url=info.url,
                commercial_ok=info.commercial_ok,
                modifications_ok=info.modifications_ok,
                attribution_required=info.attribution_required,
                share_alike=info.share_alike,
                risk=info.risk,
                notes=info.notes,
            )
            s.add(row)
            s.flush()
        return row

    @staticmethod
    def _drop_orphan(s: Session, layout: ProjectLayout, a: MediaAsset) -> None:
        """Delete an asset nobody references any more — only if it was never downloaded or approved."""
        if a.origin != "provider" or a.download_status != "not_downloaded":
            return
        if a.approval != Approval.CANDIDATE:
            return
        if s.scalar(select(SceneMedia).where(SceneMedia.asset_id == a.id).limit(1)) is not None:
            return
        if a.thumbnail_path:
            layout.absolute(a.thumbnail_path).unlink(missing_ok=True)
        s.delete(a)

    @staticmethod
    def _set_media_status(s: Session, sc: Scene, attention: bool) -> None:
        if sc.status in (SceneStatus.RECORDED, SceneStatus.READY_FOR_EDIT):
            return
        if attention:
            sc.status = SceneStatus.NEEDS_ATTENTION
            return
        cov = MediaService._coverage(s, sc)
        if cov.approved and cov.fraction >= 1.0:
            sc.status = SceneStatus.MEDIA_READY
        elif sc.status in (SceneStatus.NEEDS_ATTENTION, SceneStatus.MEDIA_READY):
            sc.status = SceneStatus.APPROVED if sc.approved else SceneStatus.DRAFT

    # ------------------------------------------------------------------ review

    def approve(self, project_id: str, scene_id: str, asset_id: str, acknowledge_license: bool = False) -> AssetDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            a = self._asset(s, asset_id)
            info = self._license_info(a)
            if info.risk == "red":
                raise ValidationError(
                    f"This item cannot be approved: {info.name}. {info.notes} "
                    "Choose another item, or import your own material with known rights."
                )
            if info.risk == "amber" and not (a.license_acknowledged or acknowledge_license):
                raise LicenseAcknowledgementRequired(info)
            link = s.get(SceneMedia, (scene_id, asset_id))
            if link is None:
                if s.get(Scene, scene_id) is None:
                    raise ValidationError("Scene not found.")
                link = SceneMedia(scene_id=scene_id, asset_id=asset_id, rank=0, relevance=0.0)
                s.add(link)
            link.approval = Approval.APPROVED
            a.approval = Approval.APPROVED
            if info.risk == "amber":
                a.license_acknowledged = True
            if a.download_status in ("not_downloaded", "failed", "cancelled") and a.origin == "provider":
                a.download_status = "queued"
                a.download_error = None
            s.flush()
            self._set_media_status(s, s.get(Scene, scene_id), False)
            return self._dto(h.layout, a, link)

    def reject(self, project_id: str, scene_id: str, asset_id: str) -> AssetDTO:
        h = self.projects.open_project(project_id)
        with h.session() as s:
            a = self._asset(s, asset_id)
            link = s.get(SceneMedia, (scene_id, asset_id))
            if link is None:
                raise ValidationError("This item is not linked to the scene.")
            link.approval = Approval.REJECTED
            link.pinned = False
            s.flush()
            self._refresh_asset_approval(s, a)
            self._set_media_status(s, link.scene, False)
            return self._dto(h.layout, a, link)

    def reset_review(self, project_id: str, scene_id: str, asset_id: str) -> AssetDTO:
        """Undo approve/reject: back to candidate. Downloaded files are kept."""
        h = self.projects.open_project(project_id)
        with h.session() as s:
            a = self._asset(s, asset_id)
            link = s.get(SceneMedia, (scene_id, asset_id))
            if link is None:
                raise ValidationError("This item is not linked to the scene.")
            link.approval = Approval.CANDIDATE
            link.pinned = True  # user decision: keep it when the scene is searched again
            s.flush()
            self._refresh_asset_approval(s, a)
            self._set_media_status(s, link.scene, False)
            return self._dto(h.layout, a, link)

    def assign(self, project_id: str, asset_id: str, scene_id: str) -> AssetDTO:
        """Link an existing asset to (another) scene, e.g. by drag and drop. Keeps it approved if it already is."""
        h = self.projects.open_project(project_id)
        with h.session() as s:
            a = self._asset(s, asset_id)
            sc = s.get(Scene, scene_id)
            if sc is None:
                raise ValidationError("Scene not found.")
            link = s.get(SceneMedia, (scene_id, asset_id))
            if link is None:
                link = SceneMedia(scene_id=scene_id, asset_id=asset_id, rank=0, relevance=0.0, pinned=True)
                link.approval = Approval.APPROVED if a.approval == Approval.APPROVED else Approval.CANDIDATE
                s.add(link)
            elif link.approval == Approval.REJECTED:
                link.approval = Approval.CANDIDATE
                link.pinned = True
            s.flush()
            self._set_media_status(s, sc, False)
            return self._dto(h.layout, a, link)

    def unassign(self, project_id: str, scene_id: str, asset_id: str) -> None:
        """Remove the link between a scene and an asset. The asset (and any downloaded file) stays in the library."""
        h = self.projects.open_project(project_id)
        with h.session() as s:
            link = s.get(SceneMedia, (scene_id, asset_id))
            if link is None:
                return
            a, sc = link.asset, link.scene
            s.delete(link)
            s.flush()
            self._refresh_asset_approval(s, a)
            self._set_media_status(s, sc, False)

    @staticmethod
    def _refresh_asset_approval(s: Session, a: MediaAsset) -> None:
        links = s.scalars(select(SceneMedia).where(SceneMedia.asset_id == a.id)).all()
        a.approval = Approval.APPROVED if any(ln.approval == Approval.APPROVED for ln in links) else Approval.CANDIDATE

    # ------------------------------------------------------------------ downloads

    def pending_downloads(self, project_id: str) -> list[str]:
        """Approved provider assets that still need (or were interrupted while) downloading."""
        h = self.projects.open_project(project_id)
        with h.session() as s:
            return list(
                s.scalars(
                    select(MediaAsset.id).where(
                        MediaAsset.approval == Approval.APPROVED,
                        MediaAsset.origin == "provider",
                        MediaAsset.download_status.in_(("queued", "downloading")),
                    )
                ).all()
            )

    def cancel_download(self, asset_id: str) -> None:
        with self._dl_lock:
            ev = self._downloads.get(asset_id)
        if ev is not None:
            ev.set()

    def is_downloading(self, asset_id: str) -> bool:
        with self._dl_lock:
            return asset_id in self._downloads

    def download(
        self, project_id: str, asset_id: str, progress: Callable[[int, int | None], None] | None = None
    ) -> AssetDTO:
        """Blocking download of an approved asset into Media/Scene_XXX (call from a worker thread)."""
        h = self.projects.open_project(project_id)
        with self._dl_lock:
            if asset_id in self._downloads:
                raise ValidationError("This item is already downloading.")
            cancel = threading.Event()
            self._downloads[asset_id] = cancel
        try:
            return self._download(h, asset_id, progress, cancel)
        finally:
            with self._dl_lock:
                self._downloads.pop(asset_id, None)

    def _download(self, h: ProjectHandle, asset_id: str, progress, cancel: threading.Event) -> AssetDTO:
        with h.session() as s:
            a = self._asset(s, asset_id)
            if a.approval != Approval.APPROVED:
                raise ValidationError("Only approved media is downloaded. Approve it for a scene first.")
            if self._license_info(a).risk == "red":
                raise ValidationError("Media with an unusable license is never downloaded.")
            if a.download_status == "done" and a.local_path and h.layout.absolute(a.local_path).is_file():
                return self._dto(h.layout, a)
            if not a.original_url:
                raise ValidationError("The source did not provide a download address for this item.")
            first_scene = s.scalar(
                select(Scene)
                .join(SceneMedia, SceneMedia.scene_id == Scene.id)
                .where(SceneMedia.asset_id == a.id, SceneMedia.approval == Approval.APPROVED)
                .order_by(Scene.order_index)
                .limit(1)
            )
            folder = h.layout.scene_media_dir(first_scene.stable_key) if first_scene else h.layout.root / "Media"
            provider, src_url, fmt = a.provider, a.original_url, a.file_format
            stem = f"{a.provider}_{_slug(a.provider_asset_id or a.id, 30)}_{_slug(a.title)}"
            a.download_status = "downloading"
            a.download_error = None
        http = self.http_factory()
        status, error, dest, size, sha = "failed", None, None, None, None
        try:
            url = self._provider(http, provider).resolve_download(src_url) if provider in ALL_PROVIDERS else src_url
            ext = (Path(url.split("?", 1)[0]).suffix.lower() or f".{fmt or 'bin'}")[:6]
            dest = folder / f"{stem}{ext}"
            size, sha = download_file(http, url, dest, progress, cancel)
            status = "done"
        except DownloadCancelled:
            status, error = "cancelled", "Download cancelled. Partial data is kept; download again to resume."
        except (FetchError, ValidationError) as exc:
            error = str(exc)
        except OSError as exc:
            error = f"Could not write the file: {exc}"
        finally:
            http.close()

        info = None
        if status == "done" and dest is not None:
            _, ffprobe = self.tools()
            if ffprobe:
                try:
                    info = mprobe.probe(ffprobe, dest)
                except (ValueError, OSError) as exc:
                    status, error = "failed", f"The downloaded file is not valid media ({exc}). It was kept at {dest}."
        with h.session() as s:
            a = self._asset(s, asset_id)
            a.download_status = status
            a.download_error = error
            if status == "done" and dest is not None:
                a.local_path = h.layout.relative(dest)
                a.file_size, a.sha256 = size, sha
                a.downloaded_at = utcnow()
                a.file_format = dest.suffix.lstrip(".").lower() or a.file_format
                if info is not None:
                    self._apply_info(a, info)
                if not a.thumbnail_path:
                    self._make_thumb(h.layout, a, dest)
            elif status == "failed" and dest is not None and dest.is_file():
                a.local_path = h.layout.relative(dest)
            dto = self._dto(h.layout, a)
        if status == "cancelled":
            raise DownloadCancelled(error)
        if status != "done":
            raise FetchError(error or "Download failed.")
        return dto

    @staticmethod
    def _apply_info(a: MediaAsset, info: mprobe.MediaInfo) -> None:
        if info.kind in ("video", "image", "audio"):
            a.kind = info.kind if a.kind != "graphic" else a.kind
        a.duration_us = info.duration_us or a.duration_us
        a.width = info.width or a.width
        a.height = info.height or a.height
        a.fps = info.fps
        a.codec = info.codec

    def _make_thumb(self, layout: ProjectLayout, a: MediaAsset, src: Path) -> None:
        ffmpeg, _ = self.tools()
        if not ffmpeg or a.kind == "audio":
            return
        dest = layout.data_dir / "cache" / "thumbs" / f"{a.id}.jpg"
        at = 1.0 if a.kind == "video" and (a.duration_us or 0) > 2_000_000 else 0.0
        if mprobe.make_thumbnail(ffmpeg, src, dest, at_s=at):
            a.thumbnail_path = layout.relative(dest)
            a.phash = mprobe.dhash(ffmpeg, dest)

    # ------------------------------------------------------------------ local import

    def import_local(
        self,
        project_id: str,
        files: list[Path],
        license_code: str,
        scene_id: str | None = None,
        creator: str | None = None,
    ) -> list[AssetDTO]:
        """Copy files into the project (never move) with a declared license. Blocking (copy + probe)."""
        if license_code not in LOCAL_LICENSE_CHOICES:
            raise ValidationError("Choose the license of the files.")
        info = known(license_code) if not license_code.startswith("cc-") else from_creative_commons(license_code)
        if info.attribution_required and info.risk != "red" and not (creator and creator.strip()):
            raise ValidationError(f"{info.name} requires attribution: enter the creator's name.")
        _, ffprobe = self.tools()
        h = self.projects.open_project(project_id)
        with h.session() as s:
            sc = s.get(Scene, scene_id) if scene_id else None
            if scene_id and sc is None:
                raise ValidationError("Scene not found.")
            folder = h.layout.scene_media_dir(sc.stable_key) if sc else h.layout.root / "Media" / "Imported"
        out: list[AssetDTO] = []
        problems: list[str] = []
        for src in files:
            src = Path(src)
            ext = src.suffix.lower()
            if not src.is_file():
                problems.append(f"{src.name}: file not found")
                continue
            if ext not in VIDEO_EXT | IMAGE_EXT | AUDIO_EXT:
                problems.append(f"{src.name}: unsupported file type")
                continue
            mi = None
            if ffprobe:
                try:
                    mi = mprobe.probe(ffprobe, src)
                except (ValueError, OSError) as exc:
                    problems.append(f"{src.name}: {exc}")
                    continue
            folder.mkdir(parents=True, exist_ok=True)
            dest = folder / src.name
            n = 2
            while dest.exists():
                dest = folder / f"{src.stem}_{n}{src.suffix}"
                n += 1
            sha = _sha256(src)
            with h.session() as s:
                dup = s.scalar(select(MediaAsset).where(MediaAsset.sha256 == sha).limit(1))
                if dup is not None:
                    a = dup
                else:
                    shutil.copy2(src, dest)
                    kind = (
                        mi.kind if mi else ("video" if ext in VIDEO_EXT else "image" if ext in IMAGE_EXT else "audio")
                    )
                    a = MediaAsset(
                        project_id=project_id,
                        kind=kind,
                        origin="local",
                        provider=None,
                        provider_asset_id=None,
                        creator=creator.strip() if creator else None,
                        license_id=self._license_row(s, info).id,
                        attribution_text=attribution_text(src.stem, creator, "own files", info, None)
                        if info.attribution_required
                        else None,
                        title=src.stem,
                        file_format=ext.lstrip("."),
                        local_path=h.layout.relative(dest),
                        file_size=dest.stat().st_size,
                        sha256=sha,
                        download_status="done",
                        downloaded_at=utcnow(),
                        approval=Approval.CANDIDATE,
                        license_acknowledged=True,  # the user declared the license themselves
                    )
                    s.add(a)
                    s.flush()
                    if mi:
                        self._apply_info(a, mi)
                    self._make_thumb(h.layout, a, dest)
                link = None
                if sc is not None:
                    link = s.get(SceneMedia, (sc.id, a.id))
                    if link is None:
                        link = SceneMedia(scene_id=sc.id, asset_id=a.id, rank=0, relevance=1.0, pinned=True)
                        s.add(link)
                    # Assigning own material to a scene is an explicit choice: approve unless the license is red.
                    link.approval = Approval.APPROVED if info.risk != "red" else Approval.CANDIDATE
                    s.flush()
                    self._refresh_asset_approval(s, a)
                    self._set_media_status(s, s.get(Scene, sc.id), False)
                out.append(self._dto(h.layout, a, link))
        if problems and not out:
            raise ValidationError("No files were imported:\n" + "\n".join(problems))
        if problems:
            log.warning("Some files were not imported: %s", problems)
        return out

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _asset(s: Session, asset_id: str) -> MediaAsset:
        a = s.get(MediaAsset, asset_id)
        if a is None:
            raise ValidationError("Media item not found.")
        return a

    @staticmethod
    def _license_info(a: MediaAsset) -> LicenseInfo:
        lic = a.license
        if lic is None:
            return known("unknown")
        return LicenseInfo(
            code=lic.code,
            name=lic.name,
            url=lic.url,
            commercial_ok=lic.commercial_ok,
            modifications_ok=lic.modifications_ok,
            attribution_required=lic.attribution_required,
            share_alike=lic.share_alike,
            risk=lic.risk,  # type: ignore[arg-type]
            notes=lic.notes,
        )

    def _dto(self, layout: ProjectLayout, a: MediaAsset, link: SceneMedia | None = None) -> AssetDTO:
        provider_name = ALL_PROVIDERS[a.provider].display_name if a.provider in ALL_PROVIDERS else "Imported file"
        local = layout.absolute(a.local_path) if a.local_path else None
        thumb = layout.absolute(a.thumbnail_path) if a.thumbnail_path else None
        return AssetDTO(
            id=a.id,
            kind=a.kind,
            origin=a.origin,
            provider=a.provider,
            provider_name=provider_name,
            title=a.title,
            description=a.description or "",
            creator=a.creator,
            creator_url=a.creator_url,
            page_url=a.page_url,
            preview_url=a.preview_url,
            license=self._license_info(a),
            license_acknowledged=a.license_acknowledged,
            attribution=a.attribution_text or "",
            width=a.width,
            height=a.height,
            duration_s=a.duration_us / 1e6 if a.duration_us else None,
            file_format=a.file_format,
            local_path=str(local) if local and local.is_file() else None,
            thumbnail=str(thumb) if thumb and thumb.is_file() else None,
            download_status=a.download_status,
            download_error=a.download_error,
            file_size=a.file_size,
            approval=a.approval,
            scene_id=link.scene_id if link else None,
            link_approval=link.approval if link else None,
            relevance=link.relevance if link else None,
            rank=link.rank if link else None,
            query_used=link.query_used if link else None,
            pinned=link.pinned if link else False,
        )

    def resolve_preview(self, project_id: str, asset_id: str) -> str | None:
        """A playable URL or local path for previewing, resolving provider manifests when needed."""
        dto = self.get_asset(project_id, asset_id)
        if dto.local_path:
            return dto.local_path
        if dto.preview_url:
            return dto.preview_url
        if dto.provider == "nasa" and dto.kind == "video":
            h = self.projects.open_project(project_id)
            with h.session() as s:
                manifest = self._asset(s, asset_id).original_url
            http = self.http_factory()
            try:
                from documentary_studio.media.providers.nasa import NasaProvider

                url = NasaProvider(http).resolve_preview(manifest or "")
            finally:
                http.close()
            if url:
                with h.session() as s:
                    self._asset(s, asset_id).preview_url = url
            return url
        return None


def _sha256(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()
