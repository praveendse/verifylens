from pathlib import Path
from dataclasses import dataclass
from datetime import datetime

from playwright.sync_api import sync_playwright

from app.config import Settings
from app.dto.models import (
    ArticleDTO,
    GeminiConfig,
    LabelCheckResult,
    VerificationDTO,
    VerificationMode,
)

from app.services.wikipedia_service import (
    scrape_article,
    download_infobox_image,
)
from app.services.gemini_service import describe_image, verify_image
from app.services.label_check import check_labels, needs_review
from app.services.report_service import generate_report
from app.services.concurrency import KeyedLocks
from app.services.verdict_cache import VerdictCache, cache_key

# Shared by every PipelineService (one is built per request).
VERDICT_LOCKS = KeyedLocks()

@dataclass
class PipelineResult:
    report_path: Path
    article: ArticleDTO
    verification: VerificationDTO
    labels: LabelCheckResult | None    # None in standard mode
    review_reason: str | None = None  # set when the two checks disagree
    mode: VerificationMode = "standard"  # "standard" (1 Gemini call) or "thorough" (2)
    verdict_cached_at: datetime | None = None  # set when the verdict came from the cache

class PipelineService:
    """Coordinate the complete verification workflow."""

    def __init__(
        self,
        settings: Settings,
        scraper=scrape_article,
        downloader=download_infobox_image,
        verifier=verify_image,
        reporter=generate_report,
        describer=describe_image,
        verdict_cache: VerdictCache | None = None,  # None: always ask Gemini
        verdict_locks: KeyedLocks = VERDICT_LOCKS,
    ):
        self.settings = settings
        self.scraper = scraper
        self.downloader = downloader
        self.verifier = verifier
        self.reporter = reporter
        self.describer = describer
        self.verdict_cache = verdict_cache
        self.verdict_locks = verdict_locks

    def generate_with_details(
        self,
        topic: str,
        work_dir: Path,
        mode: VerificationMode = "standard",
    ) -> PipelineResult:
        """Generate a verification report for a topic.

        mode="thorough" first asks Gemini to describe the image without the
        article (spec SRCH-15), then gives that description to the verdict call.
        """
        if mode not in ("standard", "thorough"):
            raise ValueError(f"Unknown verification mode: {mode}")

        if not self.settings.gemini_api_key:
            raise ValueError("Gemini API key not found")

        work_dir.mkdir(parents=True, exist_ok=True)

        # Step 1: Scrape and download
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=self.settings.headless
            )

            try:
                page = browser.new_page()

                article_data = self.scraper(page, topic)

                # Validate Wikipedia data
                article = ArticleDTO.model_validate(article_data)

                image_path = self.downloader(
                    page,
                    article.image_url,
                    work_dir / "downloads",
                )

            finally:
                browser.close()

        # Step 2: Gemini verification (thorough: blind description first),
        # unless the same image + article + mode + model was verified < 7 days ago.
        gemini = GeminiConfig.from_settings(self.settings)
        verification, verdict_cached_at = self._verify(article, image_path, mode, gemini)

        # Step 3 (Super mode only): label check, plain code independent of
        # Gemini, and the "needs review" flag when it and the verdict disagree.
        # Standard mode keeps the original behaviour.
        labels = review_reason = None
        if mode == "thorough":
            labels = check_labels(article.title, {
                "caption": article.image_caption,
                "alt": article.image_alt,
                "file": article.image_file,
            })
            review_reason = needs_review(verification.matches, labels.status)

        # Step 4: Generate Markdown report
        report_path = self.reporter(
            article,
            image_path,
            verification,
            work_dir / "report.md",
            labels=labels,
            review_reason=review_reason,
            mode=mode,
            verdict_cached_at=verdict_cached_at,
        )

        return PipelineResult(
            report_path=report_path,
            article=article,
            verification=verification,
            labels=labels,
            review_reason=review_reason,
            mode=mode,
            verdict_cached_at=verdict_cached_at,
        )

    def _verify(
        self, article: ArticleDTO, image_path: Path, mode: VerificationMode, gemini: GeminiConfig,
    ) -> tuple[VerificationDTO, datetime | None]:
        """The verdict and, when it came from the cache, when it was made."""
        key = cache_key(article, image_path, mode, gemini) if self.verdict_cache else None
        if key is None:
            return self._ask_gemini(article, image_path, mode, gemini), None

        hit = self.verdict_cache.get(key)
        if hit:
            return hit
        # Identical checks arriving together: the first asks Gemini, the others
        # wait here and then find its verdict (the second cache check).
        with self.verdict_locks.hold(key):
            hit = self.verdict_cache.get(key)
            if hit:
                return hit
            verification = self._ask_gemini(article, image_path, mode, gemini)
            self.verdict_cache.put(key, verification)
            return verification, None

    def _ask_gemini(
        self, article: ArticleDTO, image_path: Path, mode: VerificationMode, gemini: GeminiConfig,
    ) -> VerificationDTO:
        blind = self.describer(image_path, gemini) if mode == "thorough" else None
        verification_data = self.verifier(article, image_path, gemini, blind_description=blind)
        # Validate Gemini response (a no-op when it is already a VerificationDTO)
        return VerificationDTO.model_validate(verification_data)

    def generate(self, topic: str, work_dir: Path) -> Path:
        result = self.generate_with_details(topic, work_dir)
        return result.report_path   

    
