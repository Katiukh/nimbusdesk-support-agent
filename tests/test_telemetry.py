import unittest
from unittest.mock import patch
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from app import telemetry


class TelemetryTests(unittest.TestCase):
    def test_linked_spans(self):
        provider = TracerProvider()
        exporter = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        try:
            with patch.object(telemetry, 'TRACER', provider.get_tracer('test')):
                with telemetry.span('request'):
                    trace_id = telemetry.current_trace_id()
                    with telemetry.span('llm.attempt'):
                        self.assertEqual(telemetry.current_trace_id(), trace_id)
            child, parent = exporter.get_finished_spans()
            self.assertEqual(child.parent.span_id, parent.context.span_id)
            self.assertEqual(child.context.trace_id, parent.context.trace_id)
        finally:
            provider.shutdown()

    def test_context_redacted(self):
        result = telemetry.context_snapshot([{'role': 'user', 'content': 'PRIVATE-MARKER'}, {'role': 'assistant', 'tool_calls': [{'function': {'name':'get_account', 'arguments':'SECRET'}}]}])
        self.assertNotIn('PRIVATE-MARKER', result)
        self.assertNotIn('SECRET', result)
        self.assertIn('get_account', result)

    def test_exception_redacted(self):
        provider = TracerProvider()
        exporter = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        try:
            with patch.object(telemetry, 'TRACER', provider.get_tracer('test')):
                with self.assertRaises(RuntimeError):
                    with telemetry.span('test'):
                        raise RuntimeError('PRIVATE-MARKER')
            recorded = exporter.get_finished_spans()[0]
            self.assertFalse(recorded.events)
            self.assertEqual(recorded.attributes['error.type'], 'RuntimeError')
            self.assertNotIn('PRIVATE-MARKER', str(recorded.attributes))
        finally:
            provider.shutdown()
