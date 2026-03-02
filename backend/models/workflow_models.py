from typing import List, Optional, Any, Literal, Dict, Union
from pydantic import BaseModel, Field

class ScrapeAction(BaseModel):
    """
    Represents a single action in the scraping workflow.
    Recursive structure allows complex nested workflows (loops, conditions).
    """
    id: str = Field(..., description="Unique identifier for this action step")
    type: Literal[
        'goto',       # Navigate to a URL
        'click',      # Click an element
        'input',      # Type text into an input
        'extract',    # Extract text/attribute from an element
        'loop',       # Loop over a list of elements
        'wait',       # Wait for time or selector
        'scroll',     # Scroll the page or an element
        'condition',  # Execute actions based on a condition (if element exists)
        'go_back',    # Navigate back in history
        'screenshot', # Take a screenshot
        'hover',      # Hover over an element
        'press',      # Press a keyboard key
        'javascript', # Execute custom JavaScript
        'break',      # Break out of a loop
        'continue'    # Continue to next iteration
    ]
    name: Optional[str] = None   # Name of the field to extract, or description of the step
    selector: Optional[str] = None # CSS or XPath selector
    value: Optional[str] = None  # Value for input, wait time, attribute name, etc.
    actions: List['ScrapeAction'] = Field(default_factory=list) # Child actions (for loops, conditions)
    settings: Dict[str, Any] = Field(default_factory=dict) 
    # Settings examples: 
    # - optional: bool (if true, ignore errors)
    # - timeout: int (ms)
    # - retries: int
    # - attribute: str (for extraction, e.g., 'href', 'src')
    # - regex: str (for filtering extracted text)

    class Config:
        # Pydantic v2 handles recursion better, v1 needs update_forward_refs() called externally or string refs
        pass

ScrapeAction.update_forward_refs()

class ScrapeWorkflow(BaseModel):
    """
    Defines a complete scraping workflow.
    """
    id: str
    name: str
    start_url: str
    steps: List[ScrapeAction]
    settings: Dict[str, Any] = Field(default_factory=dict)
    # Global settings:
    # - max_concurrency
    # - max_depth
    # - proxy_settings
    # - browser_config
