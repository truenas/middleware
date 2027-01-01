from middlewared.api.base import Field, model

__all__ = ["FailoverDisabledReasonsArgs", "FailoverDisabledReasonsResult", "FailoverDisabledReasonsChangedEvent"]


@model
class FailoverDisabledReasonsArgs:
    pass


@model
class FailoverDisabledReasonsResult:
    result: list[str] = Field(description="Array of reasons why failover is currently disabled.")


@model
class FailoverDisabledReasonsChangedEvent:
    fields: "FailoverDisabledReasonsChangedEventFields" = Field(description="Event fields.")


@model
class FailoverDisabledReasonsChangedEventFields:
    disabled_reasons: list[str] = Field(description="Array of reasons why failover is currently disabled.")
