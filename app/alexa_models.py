"""The parts of Alexa's request JSON this service reads; everything else is ignored."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class AlexaModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class Application(AlexaModel):
    application_id: str


class Person(AlexaModel):
    person_id: str


class System(AlexaModel):
    application: Application
    person: Person | None = None


class Context(AlexaModel):
    system: System = Field(alias="System")


class Session(AlexaModel):
    session_id: str


class Slot(AlexaModel):
    name: str
    value: str | None = None


class Intent(AlexaModel):
    name: str
    slots: dict[str, Slot] = {}


class Request(AlexaModel):
    type: str
    timestamp: datetime
    intent: Intent | None = None


class AlexaRequest(AlexaModel):
    context: Context
    session: Session | None = None  # absent on AudioPlayer and other out-of-session requests
    request: Request

    def slot_value(self, slot_name: str) -> str | None:
        if self.request.intent is None or slot_name not in self.request.intent.slots:
            return None
        return self.request.intent.slots[slot_name].value
