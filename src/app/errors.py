class DomainError(Exception):
    def __init__(self, status, code, message, *, duplicate=None, duplicate_confirmation=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.duplicate = duplicate
        self.duplicate_confirmation = duplicate_confirmation
