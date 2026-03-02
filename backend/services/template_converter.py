from typing import List, Dict, Any, Union
import uuid
from models.workflow_models import ScrapeWorkflow, ScrapeAction

class TemplateConverter:
    """
    Converts legacy NavigationTemplates to the new flexible ScrapeWorkflow format.
    Supports both dataclass format and dict format from various sources.
    """
    
    @staticmethod
    def convert(template) -> ScrapeWorkflow:
        """
        Convert a NavigationTemplate to ScrapeWorkflow.
        
        Handles both:
        - Dataclass format (with .start_url and .steps attributes)
        - Dict format (with 'start_url' and 'steps' keys)
        """
        workflow_id = str(uuid.uuid4())
        workflow_steps: List[ScrapeAction] = []
        
        # Helper function to get attributes from both dict and object
        def get_attr(obj, key, default=None):
            if isinstance(obj, dict):
                return obj.get(key, default)
            return getattr(obj, key, default)
        
        # Get start_url and name from template
        start_url = get_attr(template, "start_url", "")
        name = get_attr(template, "name", "Converted Workflow")
        
        # 1. Initial Navigation
        if start_url:
            workflow_steps.append(ScrapeAction(
                id="start_nav",
                type="goto",
                value=start_url,
                name="Navigate to Start URL"
            ))
        
        # 2. Get steps from template
        steps = get_attr(template, "steps", [])
        
        # 3. Identify Root Listing Step
        root_step = None
        for step in steps:
            if isinstance(step, dict):
                if step.get("listing_container"):
                    root_step = step
                    break
            else:
                if getattr(step, "listing_container", None):
                    root_step = step
                    break
        
        if not root_step:
            root_step = steps[0] if steps else None
            
        if root_step:
            listing_container = get_attr(root_step, "listing_container")
            click_selector = get_attr(root_step, "click_selector")
            
            if listing_container:
                # LISTING LOOP
                loop_action = ScrapeAction(
                    id="listing_loop",
                    type="loop",
                    selector=listing_container,
                    name="Iterate Items",
                    actions=[]
                )
                
                fields = get_attr(root_step, "fields", [])
                for field in fields:
                    field_name = get_attr(field, "name", "field")
                    field_selector = get_attr(field, "selector")
                    if field_selector:
                        loop_action.actions.append(ScrapeAction(
                            id=f"extract_{field_name}",
                            type="extract",
                            selector=field_selector,
                            name=field_name,
                            settings={"attribute": get_attr(field, "attribute", "inner_text")}
                        ))
                
                if click_selector:
                    click_action = ScrapeAction(
                        id="click_detail",
                        type="click",
                        selector=click_selector,
                        name="Click Detail",
                        settings={"wait_for_nav": True},
                        actions=[]
                    )
                    
                    next_step_index = -1
                    for i, s in enumerate(steps):
                        if s == root_step:
                            next_step_index = i + 1
                            break
                    
                    if next_step_index < len(steps):
                        detail_step = steps[next_step_index]
                        detail_fields = get_attr(detail_step, "fields", [])
                        
                        for field in detail_fields:
                            field_name = get_attr(field, "name", "detail_field")
                            field_selector = get_attr(field, "selector")
                            if field_selector:
                                click_action.actions.append(ScrapeAction(
                                    id=f"extract_{field_name}",
                                    type="extract",
                                    selector=field_selector,
                                    name=field_name,
                                    settings={"attribute": get_attr(field, "attribute", "inner_text")}
                                ))
                        
                        click_action.actions.append(ScrapeAction(
                            id="return_to_list",
                            type="go_back",
                            name="Return to Listing",
                            settings={"wait_timeout": 1000}
                        ))
                    
                    loop_action.actions.append(click_action)
                
                workflow_steps.append(loop_action)

        return ScrapeWorkflow(
            id=workflow_id,
            name=name,
            start_url=start_url,
            steps=workflow_steps
        )
