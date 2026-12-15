from pydantic_core import from_json


class AnswerStream:
    """Extract new text from the answer field of a streamed JSON object."""

    def __init__(self):
        self.buffer = ""
        self.emitted = ""

    def feed(self, chunk):
        self.buffer += chunk

        try:
            data = from_json(
                self.buffer,
                allow_partial="trailing-strings",
            )
        except ValueError:
            return ""

        if not isinstance(data, dict):
            return ""

        answer = data.get("answer")
        if not isinstance(answer, str):
            return ""

        if not answer.startswith(self.emitted):
            raise RuntimeError("Stream content mismatch")

        delta = answer[len(self.emitted):]
        self.emitted = answer
        return delta

    def validate(self, final_answer):
        if self.emitted != final_answer:
            raise RuntimeError("Final answer mismatch")
