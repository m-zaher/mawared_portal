from django.utils import timezone
from django.db import transaction
from core.services import complete_notifications

from .models import Task


def open_task(*, title: str, entity_type: str, entity_id, role: str, requester=None,
              description: str = '', due_at=None, priority: str = Task.NORMAL) -> Task:
    return Task.objects.create(
        title=title,
        entity_type=entity_type,
        entity_id=str(entity_id),
        assignee_role=role,
        requester=requester,
        description=description,
        due_at=due_at,
        priority=priority,
    )


@transaction.atomic
def close_for_entity(entity_type: str, entity_id, status: str = Task.DONE) -> int:
    tasks = Task.objects.for_entity(entity_type, entity_id).open()
    task_ids = list(tasks.select_for_update().values_list('pk', flat=True))
    for task_id in task_ids:
        complete_notifications('Task', task_id)
    return tasks.update(
        status=status,
        completed_at=timezone.now(),
        updated_at=timezone.now(),
    )
