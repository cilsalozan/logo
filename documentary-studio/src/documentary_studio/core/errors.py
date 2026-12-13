"""Domain exceptions. UI code shows ``str(exc)`` of these to the user, so messages must be human-readable."""


class DocumentaryStudioError(Exception):
    """Base class for all expected (user-facing) errors."""


class ValidationError(DocumentaryStudioError):
    pass


class ProjectNotFoundError(DocumentaryStudioError):
    pass


class ProjectFolderError(DocumentaryStudioError):
    pass


class DatabaseVersionError(DocumentaryStudioError):
    pass
