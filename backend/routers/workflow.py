from fastapi import APIRouter, HTTPException, BackgroundTasks
from typing import Dict, Any, List, Optional
from models.workflow_models import ScrapeWorkflow
from services.workflow_executor import WorkflowExecutor
from services.navigation_template_replay import NavigationTemplate
from services.template_converter import TemplateConverter
from playwright.async_api import async_playwright

try:
    from pydantic import BaseModel
except ImportError:
    pass

router = APIRouter(prefix="/api/workflow", tags=["Workflow"])

# In-memory storage for demo purposes
workflows: Dict[str, ScrapeWorkflow] = {}

class ExecutionResponse(BaseModel):
    success: bool
    data: List[Dict[str, Any]]
    error: Optional[str] = None
    workflow_id: str


@router.post("/convert", response_model=ScrapeWorkflow)
async def convert_template(template: NavigationTemplate):
    """
    Convert a legacy NavigationTemplate to a new ScrapeWorkflow.
    This allows migrating existing templates to the new Octoparse-like engine.
    """
    try:
        workflow = TemplateConverter.convert(template)
        workflows[workflow.id] = workflow
        return workflow
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/execute")
async def execute_workflow(workflow: ScrapeWorkflow):
    """
    Execute a workflow.
    In a real system, this should likely generate a Job ID and run in background.
    For this demo/analysis, we run it synchronously (with simple playwright launch).
    """
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context()
            page = await context.new_page()
            
            executor = WorkflowExecutor(page)
            result = await executor.run(workflow)
            
            await browser.close()
            return result
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/{workflow_id}", response_model=ScrapeWorkflow)
async def get_workflow(workflow_id: str):
    if workflow_id not in workflows:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return workflows[workflow_id]
