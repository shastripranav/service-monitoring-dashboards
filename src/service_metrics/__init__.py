"""Alternative names for the ai_monitor classes. New code should import ai_monitor."""

from ai_monitor import AgentMetrics, ModelMetrics, track_inference
from ai_monitor import LLMMetrics as RequestMetrics
from ai_monitor import track_llm_call as track_request

__all__ = ["AgentMetrics", "ModelMetrics", "RequestMetrics", "track_inference", "track_request"]
