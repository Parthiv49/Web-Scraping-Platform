"""
Navigation Recorder
===================
Records all user navigation actions live during browsing.
Hooks into Playwright page events to capture clicks, scrolls, URL changes, etc.
"""

import asyncio
import logging
from typing import List, Dict, Any, Optional, Callable
from playwright.async_api import Page, ElementHandle
from urllib.parse import urlparse

from .models import RecordedAction, ActionType, NavigationTemplate
from .container_detector import ContainerDetector

logger = logging.getLogger(__name__)


class NavigationRecorder:
    """
    Records user navigation actions in real-time.
    
    Features:
    - Hooks into Playwright events
    - Records clicks, scrolls, pagination
    - Detects URL changes and SPA navigation
    - Automatically identifies actions within repeating items
    """
    
    def __init__(self, page: Page, logger_callback: Optional[Callable] = None):
        self.page = page
        self.logger_callback = logger_callback or print
        self.actions: List[RecordedAction] = []
        self.current_url: str = ""
        self.container_detector = ContainerDetector()
        self.is_recording = False
        self._last_container: Optional[str] = None
        
    async def start_recording(self) -> None:
        """Start recording navigation"""
        self.is_recording = True
        self.current_url = self.page.url
        self.actions = []
        
        # Set up event listeners
        self.page.on("framenavigated", self._on_navigation)
        
        self.log("🎬 Recording started")
        
    async def stop_recording(self) -> List[RecordedAction]:
        """Stop recording and return actions"""
        self.is_recording = False
        self.log(f"⏹️  Recording stopped. Captured {len(self.actions)} actions")
        return self.actions
    
    async def record_click(
        self,
        selector: str,
        element: Optional[ElementHandle] = None
    ) -> RecordedAction:
        """
        Record a click action.
        
        Args:
            selector: CSS/XPath selector of clicked element
            element: Optional ElementHandle for pattern detection
            
        Returns:
            RecordedAction
        """
        if not self.is_recording:
            return None
        
        # Wait a moment for navigation to potentially complete
        await asyncio.sleep(0.5)
        
        from_url = self.current_url
        to_url = self.page.url
        
        # Detect if click was within a repeating container
        within_item = False
        item_container = None
        inner_selector = None
        
        if element:
            try:
                # Detect repeating container
                container_info = await self.container_detector.detect_repeating_container(
                    self.page, selector
                )
                
                if container_info:
                    within_item = True
                    item_container = container_info["item_container"]
                    inner_selector = container_info["inner_click"]
                    self._last_container = item_container
                    
                    self.log(f"   ↳ Click inside repeating item")
                    self.log(f"   ↳ Container: {item_container}")
                    self.log(f"   ↳ Inner: {inner_selector}")
                    
            except Exception as e:
                logger.debug(f"Container detection failed: {e}")
        
        # Determine action type
        if from_url != to_url:
            action_type = ActionType.CLICK_ITEM if within_item else ActionType.CLICK
        else:
            # Same page - might be SPA or accordion
            action_type = ActionType.CLICK
        
        action = RecordedAction(
            type=action_type,
            selector=selector,
            url=to_url,
            within_item=within_item,
            item_container=item_container,
            inner_selector=inner_selector,
            metadata={
                "from_url": from_url,
                "to_url": to_url,
                "navigation": from_url != to_url
            }
        )
        
        self.actions.append(action)
        self.current_url = to_url
        
        self.log(f"📝 Click: {selector[:60]}")
        if from_url != to_url:
            self.log(f"   → {to_url[:60]}")
        
        return action
    
    async def record_scroll(self, y_position: int) -> RecordedAction:
        """Record a scroll action"""
        if not self.is_recording:
            return None
        
        action = RecordedAction(
            type=ActionType.SCROLL,
            url=self.current_url,
            metadata={"y": y_position}
        )
        
        self.actions.append(action)
        self.log(f"📜 Scroll to {y_position}px")
        
        return action
    
    async def record_pagination(self, selector: str, pagination_type: str = "next") -> RecordedAction:
        """
        Record a pagination action.
        
        Args:
            selector: Selector of pagination element
            pagination_type: 'next', 'load_more', 'infinite_scroll'
        """
        if not self.is_recording:
            return None
        
        action = RecordedAction(
            type=ActionType.PAGINATION,
            selector=selector,
            url=self.page.url,
            metadata={"pagination_type": pagination_type}
        )
        
        self.actions.append(action)
        self.log(f"📄 Pagination ({pagination_type}): {selector[:60]}")
        
        return action
    
    async def record_back_navigation(self) -> RecordedAction:
        """Record browser back navigation"""
        if not self.is_recording:
            return None
        
        from_url = self.current_url
        await self.page.go_back()
        await asyncio.sleep(0.5)
        to_url = self.page.url
        
        action = RecordedAction(
            type=ActionType.BACK,
            url=to_url,
            metadata={"from_url": from_url}
        )
        
        self.actions.append(action)
        self.current_url = to_url
        
        self.log(f"⬅️  Back: {to_url[:60]}")
        
        return action
    
    async def _on_navigation(self, frame) -> None:
        """Handle frame navigation events"""
        if not self.is_recording or not frame.url:
            return
        
        # Only track main frame
        if frame != self.page.main_frame:
            return
        
        new_url = frame.url
        
        # Detect URL change (SPA navigation)
        if new_url != self.current_url:
            # Check if this was already captured by a click
            if not self.actions or self.actions[-1].url != new_url:
                action = RecordedAction(
                    type=ActionType.URL_CHANGE,
                    url=new_url,
                    metadata={"from_url": self.current_url}
                )
                self.actions.append(action)
                self.log(f"🔗 URL change: {new_url[:60]}")
            
            self.current_url = new_url
    
    def get_actions(self) -> List[RecordedAction]:
        """Get all recorded actions"""
        return self.actions
    
    def get_last_container(self) -> Optional[str]:
        """Get the last detected repeating container"""
        return self._last_container
    
    def clear(self) -> None:
        """Clear all recorded actions"""
        self.actions = []
        self._last_container = None
        self.log("🗑️  Actions cleared")
    
    def log(self, message: str) -> None:
        """Log message"""
        if self.logger_callback:
            self.logger_callback(message)
        logger.info(message)
    
    def to_dict(self) -> Dict[str, Any]:
        """Export to dictionary"""
        return {
            "current_url": self.current_url,
            "actions": [a.to_dict() for a in self.actions],
            "is_recording": self.is_recording
        }
