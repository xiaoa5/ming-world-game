"""Read-only Ming normative source-pack and fixed-string search API."""

from .agent_context import (
    HISTORICAL_RESEARCH_CASES,
    HistoricalResearchRequest,
    build_historical_research_request,
)
from .agent_research import (
    HistoricalResearchError,
    OfficialEvidenceBrief,
    OfficialResearchResult,
    OfficialResearchTrace,
    official_research_result_payload,
    research_official_evidence,
)
from .model import (
    HistoricalAliasGroup,
    HistoricalOfficeProfile,
    HistoricalPassage,
    HistoricalPassageView,
    HistoricalSearchBudget,
    HistoricalSearchHit,
    HistoricalSearchQuery,
    HistoricalSearchTrace,
    HistoricalSourcePack,
    HistoricalSourcePackIdentity,
    HistoricalWork,
)
from .pack import (
    SOURCE_PACK_CONTENT_SHA256,
    SOURCE_PACK_ID,
    SOURCE_PACK_METADATA_SHA256,
    SOURCE_PACK_VERSION,
    HistoricalSourcePackError,
    clear_historical_source_pack_cache,
    load_historical_source_pack,
)
from .search import (
    HistoricalSearchBackendUnavailable,
    HistoricalSearchError,
    read_historical_passage,
    search_historical_sources,
    search_historical_sources_with_trace,
)
from .text_safety import HistoricalTextSafetyError


__all__ = [
    "HISTORICAL_RESEARCH_CASES",
    "HistoricalAliasGroup",
    "HistoricalOfficeProfile",
    "HistoricalPassage",
    "HistoricalPassageView",
    "HistoricalResearchError",
    "HistoricalResearchRequest",
    "HistoricalSearchBackendUnavailable",
    "HistoricalSearchBudget",
    "HistoricalSearchError",
    "HistoricalSearchHit",
    "HistoricalSearchQuery",
    "HistoricalSearchTrace",
    "HistoricalSourcePack",
    "HistoricalSourcePackError",
    "HistoricalSourcePackIdentity",
    "HistoricalTextSafetyError",
    "HistoricalWork",
    "OfficialEvidenceBrief",
    "OfficialResearchResult",
    "OfficialResearchTrace",
    "SOURCE_PACK_CONTENT_SHA256",
    "SOURCE_PACK_ID",
    "SOURCE_PACK_METADATA_SHA256",
    "SOURCE_PACK_VERSION",
    "build_historical_research_request",
    "clear_historical_source_pack_cache",
    "load_historical_source_pack",
    "official_research_result_payload",
    "read_historical_passage",
    "research_official_evidence",
    "search_historical_sources",
    "search_historical_sources_with_trace",
]
