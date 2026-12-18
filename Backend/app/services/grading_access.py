"""Teacher access to grades and private AI drafts."""
from fastapi import HTTPException

from app.models.module import Module


def grading_module(db, module_id, user):
    module = db.get(Module, module_id)
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")
    if module.teacher_id != user.id and user.role != "admin":
        raise HTTPException(status_code=403, detail="Not authorized for this module")
    return module
