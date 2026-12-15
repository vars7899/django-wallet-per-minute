from rest_framework.exceptions import APIException


class BusinessRuleError(APIException):
    """A well-formed request that breaks a business rule.

    Always HTTP 400, with a stable machine-readable `code` next to the human `detail`,
    e.g. {"code": "invalid_transition", "detail": "Can't end this session: ..."}.
    """

    status_code = 400

    def __init__(self, code, detail):
        super().__init__({"code": code, "detail": detail})
