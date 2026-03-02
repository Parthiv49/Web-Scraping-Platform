from typing import Optional
from enum import Enum

class RenderingType(Enum):
    SSR = "SSR"
    CSR = "CSR"
    HYBRID = "HYBRID"

class ClassificationResult:
    def __init__(self, framework: str, confidence: float, rendering_type: RenderingType, rendering_confidence: float):
        self.framework = framework
        self.framework_confidence = confidence
        self.rendering_type = rendering_type
        self.rendering_confidence = rendering_confidence

class WebsiteClassifier:
    def __init__(self, client):
        self.client = client

    async def classify(self, url: str, raw_html: str, rendered_html: str, headers: dict):
        return ClassificationResult("Modern", 0.9, RenderingType.HYBRID, 0.9)

def get_llm_client():
    """Mock LLM client for now - returns None to disable AI features"""
    return None

class MockLLMClient:
    """Mock LLM client that returns predefined responses"""
    async def complete(self, prompt: str) -> str:
        # Return a mock response for location extraction
        return '{"coordinates": {"lat": 12.9716, "lng": 77.5946}, "address": "Bengaluru, Karnataka, India", "place_name": "Bengaluru"}'
    
    async def complete_with_image(self, prompt: str, base64_image: str) -> dict:
        return {"text": "Mock vision extraction result", "mock": True}
