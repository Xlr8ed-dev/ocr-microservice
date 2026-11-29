from app.schemas.analysis import (
    AnalysisAccepted,
    DocumentAnalysisListItem,
    DocumentAnalysisOut,
    DocumentAnalyzeRequest,
    ImageAnalysisListItem,
    ImageAnalysisOut,
    ImageAnalyzeRequest,
)
from app.schemas.auth import AuthUserProfile, CurrentUserOut
from app.schemas.batch import (
    BatchCreatedResponse,
    BatchJobItem,
    BatchJobStatusItem,
    BatchListItem,
    BatchOut,
    FileInput,
)
from app.schemas.common import (
    ErrorResponse,
    PaginatedResponse,
    PaginationMeta,
    StatusResponse,
)
from app.schemas.document import (
    Block,
    DocumentJobOut,
    DocumentListOut,
    DocumentMetadata,
    DocumentOutput,
    DocumentTypeInfo,
    DocumentTypeListOut,
    HeadingBlock,
    ImageBlock,
    ListBlock,
    PageBreakBlock,
    ParagraphBlock,
    TableBlock,
)
from app.schemas.event import EventCreate, EventOut, EventUpdate
from app.schemas.extraction import (
    ExtractionFieldEdit,
    ExtractionListItem,
    ExtractionOut,
    ExtractionPatchRequest,
    ExtractionResultField,
)
from app.schemas.flow import FlowOut
from app.schemas.image import ImageJobOut, ImageListOut, ImageTypeInfo, ImageTypeListOut
from app.schemas.ocr import (
    AddressOCR,
    OCRCallbackPayload,
    OCRJobAccepted,
    OCRJobDetail,
    OCRResult,
)
from app.schemas.stats import (
    NeedsReviewCountOut,
    StatsOverviewOut,
    StatusCountItem,
    TemplateUsageItem,
)
from app.schemas.template import (
    TemplateCategoryListOut,
    TemplateCategoryOut,
    TemplateField,
    TemplateListItem,
    TemplateOut,
)
from app.schemas.visitor import (
    AddressOut,
    DuplicateInfo,
    EventDetails,
    EventInfo,
    FlowOptions,
    SecondaryOCROut,
    VisitingCardInput,
    VisitingCardOut,
    VisitingCardPrimary,
    VisitingCardSecondary,
    VisitorAccepted,
    VisitorCreate,
    VisitorListOut,
    VisitorOut,
    VisitorUpdate,
)
from app.schemas.workflow import (
    WorkflowRunOut,
    WorkflowStepInfo,
    WorkflowTriggerRequest,
)

__all__ = [  # noqa: RUF022 - kept in groups, not sorted by name
    # common
    "ErrorResponse",
    "PaginatedResponse",
    "PaginationMeta",
    "StatusResponse",
    # auth
    "AuthUserProfile",
    "CurrentUserOut",
    # event
    "EventCreate",
    "EventUpdate",
    "EventOut",
    # visitor
    "AddressOut",
    "DuplicateInfo",
    "EventDetails",
    "EventInfo",
    "FlowOptions",
    "SecondaryOCROut",
    "VisitorAccepted",
    "VisitorCreate",
    "VisitorListOut",
    "VisitorOut",
    "VisitorUpdate",
    "VisitingCardInput",
    "VisitingCardOut",
    "VisitingCardPrimary",
    "VisitingCardSecondary",
    # ocr
    "AddressOCR",
    "OCRCallbackPayload",
    "OCRJobAccepted",
    "OCRJobDetail",
    "OCRResult",
    # workflow
    "WorkflowRunOut",
    "WorkflowStepInfo",
    "WorkflowTriggerRequest",
    # flow
    "FlowOut",
    # document
    "Block",
    "DocumentJobOut",
    "DocumentListOut",
    "DocumentMetadata",
    "DocumentOutput",
    "DocumentTypeInfo",
    "DocumentTypeListOut",
    "HeadingBlock",
    "ParagraphBlock",
    "ListBlock",
    "TableBlock",
    "PageBreakBlock",
    "ImageBlock",
    # image
    "ImageJobOut",
    "ImageListOut",
    "ImageTypeInfo",
    "ImageTypeListOut",
    # analysis
    "AnalysisAccepted",
    "DocumentAnalyzeRequest",
    "DocumentAnalysisOut",
    "DocumentAnalysisListItem",
    "ImageAnalyzeRequest",
    "ImageAnalysisOut",
    "ImageAnalysisListItem",
    # Template
    "TemplateCategoryListOut",
    "TemplateCategoryOut",
    "TemplateField",
    "TemplateListItem",
    "TemplateOut",
    # Extraction
    "ExtractionListItem",
    "ExtractionOut",
    "ExtractionResultField",
    "ExtractionFieldEdit",
    "ExtractionPatchRequest",
    # State
    "StatsOverviewOut",
    "StatusCountItem",
    "TemplateUsageItem",
    "NeedsReviewCountOut",
    "BatchCreatedResponse",
    "BatchJobItem",
    "BatchJobStatusItem",
    "BatchListItem",
    "BatchOut",
    "FileInput",
]
