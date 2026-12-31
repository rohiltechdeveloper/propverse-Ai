"""Service package exports for PropVerse AI (lazy-loaded to avoid circular imports).

AI Visual Inspection (`services.visual_inspection_service`) is separated from the
offline in-memory operational prototype modules (`in_memory_store`,
`technician_directory`, `technician_dispatch_service`, `notification_service`,
`image_storage`), which are preserved for local tests and are not used by the
production FastAPI + MySQL backend.
"""

from importlib import import_module
from typing import Any

_SUBMODULE_EXPORTS: dict[str, str] = {
    # Offline in-memory image storage prototype
    "DEFAULT_MAX_IMAGE_BYTES": "services.image_storage",
    "AllowedImageFormat": "services.image_storage",
    "ImageMetadataRepository": "services.image_storage",
    "ImageNotFoundError": "services.image_storage",
    "ImageRole": "services.image_storage",
    "ImageStorage": "services.image_storage",
    "ImageStorageError": "services.image_storage",
    "ImageUploadMetadata": "services.image_storage",
    "ImageValidationError": "services.image_storage",
    "InMemoryImageMetadataRepository": "services.image_storage",
    "LocalTemporaryImageStorage": "services.image_storage",
    "RepairImageService": "services.image_storage",
    # Offline shared in-memory state
    "InMemoryOperationsState": "services.in_memory_store",
    "get_shared_operations_store": "services.in_memory_store",
    "reset_in_memory_operations_state": "services.in_memory_store",
    # AI Engine multimodal visual inspection service
    "DEFAULT_GROQ_VISION_MODEL": "services.visual_inspection_service",
    "MAX_GROQ_VISION_IMAGES": "services.visual_inspection_service",
    "EvidenceSufficiency": "services.visual_inspection_service",
    "GroqVisionProvider": "services.visual_inspection_service",
    "ImageQuality": "services.visual_inspection_service",
    "RepairImprovement": "services.visual_inspection_service",
    "VisionImageInput": "services.visual_inspection_service",
    "VisionProvider": "services.visual_inspection_service",
    "VisualInspectionConfigurationError": "services.visual_inspection_service",
    "VisualInspectionError": "services.visual_inspection_service",
    "VisualInspectionResult": "services.visual_inspection_service",
    "VisualInspectionService": "services.visual_inspection_service",
    "VisualInspectionValidationError": "services.visual_inspection_service",
    "build_vision_inspection_messages": "services.visual_inspection_service",
    "create_groq_vision_llm": "services.visual_inspection_service",
    # Offline notification prototype
    "InMemoryNotificationProvider": "services.notification_service",
    "NotificationDeliveryRecord": "services.notification_service",
    "NotificationProvider": "services.notification_service",
    "NotificationService": "services.notification_service",
    # Offline in-memory technician directory & availability prototype
    "AvailabilityService": "services.technician_directory",
    "DuplicateTechnicianError": "services.technician_directory",
    "TechnicianAvailabilityError": "services.technician_directory",
    "TechnicianDirectoryError": "services.technician_directory",
    "TechnicianDirectoryService": "services.technician_directory",
    "TechnicianNotFoundError": "services.technician_directory",
    "TechnicianProfile": "services.technician_directory",
    # Offline in-memory job offer & dispatch prototype
    "DispatchAssignment": "services.technician_dispatch_service",
    "DispatchExecutionError": "services.technician_dispatch_service",
    "OfferStateError": "services.technician_dispatch_service",
    "OfferValidationError": "services.technician_dispatch_service",
    "ReassignmentResult": "services.technician_dispatch_service",
    "TechnicianDispatchError": "services.technician_dispatch_service",
    "TechnicianDispatchService": "services.technician_dispatch_service",
    "TechnicianJobOffer": "services.technician_dispatch_service",
}

__all__ = list(_SUBMODULE_EXPORTS.keys())


def __getattr__(name: str) -> Any:
    module_path = _SUBMODULE_EXPORTS.get(name)
    if module_path is None:
        raise AttributeError(f"module 'services' has no attribute {name!r}")
    module = import_module(module_path)
    value = getattr(module, name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
