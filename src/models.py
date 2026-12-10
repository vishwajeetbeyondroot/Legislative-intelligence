from dataclasses import dataclass, field


@dataclass
class Section:
    section_id: str
    heading: str
    text: str
    position: int


@dataclass
class Document:
    doc_id: str
    bill_id: str
    title: str
    version: str
    version_label: str
    jurisdiction: str
    published: str
    source_url: str
    status: str
    sample: bool
    notice: str
    sections: list[Section] = field(default_factory=list)

    def section(self, section_id: str) -> Section | None:
        for item in self.sections:
            if item.section_id == section_id:
                return item
        return None
