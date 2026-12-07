from pydantic import BaseModel, Field, model_validator


MAX_GUIDANCE_CHARACTERS = 4_000
MAX_GUIDANCE_MATERIAL_CHARACTERS = 200_000
MAX_GUIDANCE_FILES = 8


class SpeakerGuidanceRequest(BaseModel):
    text: str = Field(default="", max_length=MAX_GUIDANCE_CHARACTERS)
    file_paths: list[str] = Field(default_factory=list, max_length=MAX_GUIDANCE_FILES)
    file_names: list[str] = Field(default_factory=list, max_length=MAX_GUIDANCE_FILES)

    @model_validator(mode="after")
    def check_file_names(self):
        if self.file_names and len(self.file_names) != len(self.file_paths):
            raise ValueError("Provide one name per guidance file")
        return self


class SpeakerGuidanceMaterial(BaseModel):
    name: str
    characters: int


class SpeakerGuidanceSummary(BaseModel):
    text: str
    material: list[SpeakerGuidanceMaterial]
    pending_slide_ids: list[str]
