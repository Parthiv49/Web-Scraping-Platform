import asyncio
import logging
import re
from typing import List, Dict, Any, Optional, Union
from playwright.async_api import Page, ElementHandle, TimeoutError as PlaywrightTimeoutError

from models.workflow_models import ScrapeWorkflow, ScrapeAction
from services.base_extractor import extract_value

logger = logging.getLogger(__name__)

class WorkflowExecutor:
    """
    Executes a flexible scraping workflow based on recursive Action steps.
    Supports loops, conditions, extractions, variables, and interactions.
    """
    def __init__(self, page: Page):
        self.page = page
        self.results = []
        self.is_running = False
        self.should_stop = False
        self.variables = {}  # Global workflow variables

    async def run(self, workflow: ScrapeWorkflow, initial_variables: Dict[str, Any] = None) -> Dict[str, Any]:
        """
        Run the complete workflow with optional initial variables.
        """
        self.is_running = True
        self.should_stop = False
        self.results = []
        self.variables = initial_variables or {}

        try:
            logger.info(f"Starting workflow: {workflow.name} ({workflow.id})")
            
            if workflow.start_url:
                url = self._substitute(workflow.start_url)
                logger.info(f"Navigating to {url}")
                await self.page.goto(url, wait_until="domcontentloaded")
            
            # Context container for results
            for step in workflow.steps:
                if self.should_stop:
                    break
                await self._execute_step(step, context_element=None, data_container=self.results)
                
            return {
                "success": True,
                "data": self.results,
                "workflow_id": workflow.id,
                "variables": self.variables
            }
        except Exception as e:
            logger.error(f"Workflow execution failed: {e}", exc_info=True)
            return {
                "success": False,
                "error": str(e),
                "data": self.results
            }
        finally:
            self.is_running = False
            logger.info("Workflow execution finished")

    async def stop(self):
        """Stop the workflow execution."""
        self.should_stop = True
        logger.info("Stopping workflow...")

    def _substitute(self, text: str) -> str:
        """Replace {{variable}} placeholders with actual values."""
        if not text or not isinstance(text, str):
            return text
        
        # Simple string replacement for variables
        for k, v in self.variables.items():
            if v is not None:
                token = "{{" + k + "}}"
                if token in text:
                    text = text.replace(token, str(v))
        return text

    async def _execute_step(
        self, 
        step: ScrapeAction, 
        context_element: Optional[ElementHandle] = None, 
        data_container: Optional[Union[List, Dict]] = None
    ):
        """
        Execute a single action step recursively.
        """
        if self.should_stop:
            return

        try:
            scope = context_element if context_element else self.page
            
            # Substitute variables in selector/value
            # Note: variable substitution happens at runtime
            selector = self._substitute(step.selector) if step.selector else None
            value = self._substitute(step.value) if step.value else None
            
            logger.debug(f"Executing step: {step.type} (ID: {step.id})")

            # --- GOTO (Navigate to URL) ---
            if step.type == 'goto':
                target_url = value or step.value
                if target_url:
                    logger.info(f"Navigating to: {target_url}")
                    await self.page.goto(target_url, wait_until="domcontentloaded")
                    if step.settings.get('wait_timeout'):
                        await asyncio.sleep(step.settings['wait_timeout'] / 1000)
                else:
                    logger.warning(f"goto action missing URL value for step {step.id}")

            # --- LOOP (Iterate over elements) ---
            elif step.type == 'loop':
                # Find elements to iterate over
                elements = []
                if selector:
                    elements = await scope.query_selector_all(selector)
                
                # Safety limit to prevent infinite loops / memory issues
                max_items = int(step.settings.get('max_items', 1000))
                logger.info(f"Loop '{step.name or step.id}': Found {len(elements)} items (Limit: {max_items})")
                
                if not elements and step.settings.get('optional'):
                    logger.info("Loop optional and no elements found, skipping.")
                    return

                for i, el in enumerate(elements):
                    if self.should_stop or i >= max_items: break
                    
                    item_data = {} 
                    
                    # Execute child actions
                    for child_action in step.actions:
                        await self._execute_step(child_action, context_element=el, data_container=item_data)
                    
                    # Store result
                    if item_data:
                        if isinstance(data_container, list):
                            data_container.append(item_data)
                        elif isinstance(data_container, dict):
                            if step.name:
                                if step.name not in data_container:
                                    data_container[step.name] = []
                                if isinstance(data_container[step.name], list):
                                    data_container[step.name].append(item_data)

            # --- EXTRACT ---
            elif step.type == 'extract':
                val = None
                target = scope
                
                # Handle optional selector - if not provided, extract from context element
                if selector:
                    try:
                        target = await scope.query_selector(selector)
                    except Exception as e:
                        logger.warning(f"Selector query failed for '{selector}': {e}")
                        target = None
                
                if target:
                    try:
                        attribute = step.settings.get('attribute', 'text')
                        val = await extract_value(self.page, target, attribute, step.name or "")
                            
                        if val and step.settings.get('regex'):
                            match = re.search(step.settings['regex'], val)
                            if match:
                                val = match.group(0) if not match.groups() else match.group(1)
                    except Exception as e:
                        logger.warning(f"Failed to extract value: {e}")
                
                # Store in data container
                if val is not None and isinstance(data_container, dict) and step.name:
                    data_container[step.name] = val
                
                # Capture to variable if requested
                if step.settings.get('save_to_variable') and step.name and val is not None:
                    self.variables[step.name] = val
                    logger.debug(f"Saved variable {step.name} = {val[:20]}...")

            # --- CLICK ---
            elif step.type == 'click':
                target = scope
                if selector:
                    try:
                        target = await scope.query_selector(selector)
                    except Exception as e:
                        logger.warning(f"Click selector query failed: {e}")
                        target = None
                
                if target:
                    try:
                        await target.click()
                        if step.settings.get('wait_for_nav'):
                            await self.page.wait_for_load_state(step.settings.get('wait_state', 'domcontentloaded'))
                        
                        if step.settings.get('wait_timeout'):
                            await asyncio.sleep(step.settings['wait_timeout'] / 1000)
                    except Exception as e:
                        logger.warning(f"Click action failed: {e}")
                        if not step.settings.get('optional', False):
                            raise
                elif not step.settings.get('optional', False):
                    logger.warning(f"Click target not found for selector: {selector}")

            # --- INPUT ---
            elif step.type == 'input':
                target = scope
                if selector:
                    target = await scope.query_selector(selector)
                
                if target:
                    await target.fill(value or "")

            # --- HOVER ---
            elif step.type == 'hover':
                target = scope
                if selector:
                    target = await scope.query_selector(selector)
                if target:
                    await target.hover()

            # --- PRESS ---
            elif step.type == 'press':
                target = scope
                if selector:
                    target = await scope.query_selector(selector)
                else:
                    # If no selector, press globally on the page/scope
                    target = scope 
                
                if target:
                    await target.press(value or "Enter")

            # --- SCROLL ---
            elif step.type == 'scroll':
                if selector:
                    target = await scope.query_selector(selector)
                    if target:
                        await target.scroll_into_view_if_needed()
                else:
                    x = step.settings.get('x', 0)
                    y = step.settings.get('y', 1000)
                    await self.page.evaluate(f"window.scrollBy({x}, {y})")

            # --- WAIT ---
            elif step.type == 'wait':
                if selector:
                    try:
                        timeout = float(value) if value else 5000
                        await scope.wait_for_selector(selector, timeout=timeout)
                    except:
                        logger.warning(f"Timeout waiting for selector {selector}")
                elif value:
                    await asyncio.sleep(float(value) / 1000)

            # --- SCREENSHOT ---
            elif step.type == 'screenshot':
                path = step.settings.get('path', f"screenshot_{step.id}.png")
                await self.page.screenshot(path=path)

            # --- CONDITION (If / Else) ---
            elif step.type == 'condition':
                exists = False
                if selector:
                    el = await scope.query_selector(selector)
                    exists = el is not None
                
                # Support logical 'not' via settings
                if step.settings.get('negate'):
                    exists = not exists

                if exists:
                    for child in step.actions:
                        await self._execute_step(child, context_element=scope, data_container=data_container)

            # --- JAVASCRIPT ---
            elif step.type == 'javascript':
                if value:
                    result = await self.page.evaluate(value)
                    if step.name and isinstance(data_container, dict):
                        data_container[step.name] = result
                    
                    if step.settings.get('save_to_variable') and step.name:
                        self.variables[step.name] = result
            
            # --- GO BACK ---
            elif step.type == 'go_back':
                await self.page.go_back()
                if step.settings.get('wait_timeout'):
                    await asyncio.sleep(step.settings['wait_timeout'] / 1000)

        except Exception as e:
            logger.error(f"Error executing step {step.id} ({step.type}): {e}")
            if not step.settings.get('optional', False):
                raise e
