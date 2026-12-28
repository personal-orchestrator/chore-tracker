"""The parts of Alexa's request JSON this service reads; everything else is ignored."""

from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class AlexaModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel)


class Application(AlexaModel):
    application_id: str


class Device(AlexaModel):
    supported_interfaces: dict[str, Any] = {}


class System(AlexaModel):
    application: Application
    device: Device | None = None
    person: dict[str, Any] | None = None  # present when Alexa recognised the speaker's voice


class Context(AlexaModel):
    system: System = Field(alias="System")


class Session(AlexaModel):
    session_id: str


class ResolvedValue(AlexaModel):
    name: str


class ResolvedValueWrapper(AlexaModel):
    value: ResolvedValue


class ResolutionStatus(AlexaModel):
    code: str


class Resolution(AlexaModel):
    status: ResolutionStatus
    values: list[ResolvedValueWrapper] = []


class Resolutions(AlexaModel):
    resolutions_per_authority: list[Resolution]


class Slot(AlexaModel):
    name: str
    value: str | None = None
    resolutions: Resolutions | None = None  # entity resolution, for custom slot types such as KID_NAME

    @property
    def resolved_or_heard(self) -> str | None:
        """The slot value's canonical name when Alexa matched it to one (a synonym to the name), else what it heard."""
        for resolution in self.resolutions.resolutions_per_authority if self.resolutions else []:
            if resolution.status.code == "ER_SUCCESS_MATCH" and resolution.values:
                return resolution.values[0].value.name
        return self.value


class Intent(AlexaModel):
    name: str
    slots: dict[str, Slot] = {}


class Request(AlexaModel):
    type: str
    timestamp: AwareDatetime
    intent: Intent | None = None
    reason: str | None = None  # why the session ended; on SessionEndedRequest
    error: dict[str, Any] | None = None  # why Alexa rejected a response; on SessionEndedRequest with reason ERROR


class AlexaRequest(AlexaModel):
    context: Context
    session: Session | None = None  # absent on System.ExceptionEncountered
    request: Request

    @property
    def has_screen(self) -> bool:
        device = self.context.system.device
        return device is not None and "Alexa.Presentation.APL" in device.supported_interfaces

    def slot_value(self, slot_name: str) -> str | None:
        if self.request.intent is None or slot_name not in self.request.intent.slots:
            return None
        return self.request.intent.slots[slot_name].resolved_or_heard
