"""اختبارات صلاحيات موديول التدريب الحساسة."""
import csv
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from importlib import import_module
from io import BytesIO, StringIO
from unittest.mock import patch
from urllib.parse import urlencode

from django.apps import apps
from django.conf import settings
from django.http import HttpResponse
from django.test import SimpleTestCase, TestCase
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from openpyxl import load_workbook

from accounts.models import Employee, OrgUnit, Role, User
from accounts.permissions import Caps, ROLES
from core.models import AuditLog, Notification, ReferenceItem

from .models import (
    AssessmentTest,
    AttendanceRecord,
    AttendanceSheet,
    Certificate,
    EvaluationTemplate,
    EventChangeRequest,
    EventCost,
    EventDay,
    EventEvaluationLink,
    EventGroup,
    EventStateHistory,
    EventTargetUnit,
    ExternalTrainingRequest,
    GroupTargetAllocation,
    Contract,
    ContractProgram,
    ExternalEntity,
    EventSession,
    GroupCompletionReport,
    GroupCoordinator,
    GroupIssue,
    GroupReadiness,
    Hall,
    HallBooking,
    IndividualTrainingRequest,
    JobTitle,
    NeedsSurveyCycle,
    NeedsSurveyDelegation,
    NeedsSurveyRequest,
    NeedsSurveyUnit,
    Nomination,
    NominationApology,
    NominationRequest,
    NominationRequestDelegate,
    PlanItemInitiativeSettings,
    PlanItemNeed,
    RewardStatement,
    SapTransferLog,
    ScientificMaterial,
    Statuses,
    TrainingCategory,
    TrainingCenter,
    TrainingEvent,
    TrainingNeed,
    TrainingPlan,
    TrainingPlanItem,
    TrainingProgram,
    TrainingResult,
)


def make_role(code, capabilities, modules=('portal', 'training'), scope=Role.SCOPE_GLOBAL):
    return Role.objects.create(
        code=code, name=code, scope=scope,
        capabilities=list(capabilities), modules=list(modules),
    )


def make_user(username, role):
    user = User.objects.create_user(username=username, password='Str0ngPass!2026')
    if role is not None:
        user.roles.add(role)
    return user


class TrainingWorkflowAuditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.unit = OrgUnit.objects.create(code='AUDIT', name='وحدة المراجعة')
        cls.user = make_user('audit_local', make_role('AuditLocal', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_PLANS, Caps.TRAINING_EVENTS,
            Caps.TRAINING_APPROVE, Caps.TRAINING_OPERATIONS, Caps.TRAINING_NEEDS_ENTER,
            Caps.TRAINING_NEEDS_REVIEW,
        ], scope=Role.SCOPE_ORG))
        cls.user.org_unit = cls.unit
        cls.user.save()
        cls.category = TrainingCategory.objects.create(name='تصنيف المراجعة')
        cls.program = TrainingProgram.objects.create(
            name='برنامج المراجعة', category=cls.category, status=Statuses.APPROVED)
        cls.plan = TrainingPlan.objects.create(
            name='خطة المراجعة', created_by=cls.user,
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
        cls.item = TrainingPlanItem.objects.create(
            plan=cls.plan, program=cls.program, title='بند المراجعة',
            source_type='CentralInitiative', initiative_reason='تطوير')
        PlanItemInitiativeSettings.objects.create(plan_item=cls.item, target_count=10)
        cls.cycle = NeedsSurveyCycle.objects.create(
            name='حصر المراجعة', status=Statuses.OPEN,
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
        cls.survey_request = NeedsSurveyRequest.objects.create(cycle=cls.cycle)
        NeedsSurveyUnit.objects.create(
            cycle=cls.cycle, request=cls.survey_request,
            org_unit_code=cls.unit.code, org_unit_name=cls.unit.name)
        cls.need = TrainingNeed.objects.create(
            cycle=cls.cycle, org_unit_code=cls.unit.code, org_unit_name=cls.unit.name,
            title='احتياج المراجعة', target_count=10, category=cls.category,
            proposed_program=cls.program, skill_description='مهارة', status=Statuses.APPROVED)

    def setUp(self):
        self.client.force_login(self.user)

    def plan_action(self, action):
        return self.client.post(reverse('training:plan_detail', args=[self.plan.pk]), {'action': action})

    def make_event(self, status=Statuses.DRAFT):
        return TrainingEvent.objects.create(
            name='حدث المراجعة', program=self.program, created_by=self.user,
            start_date=date(2026, 3, 1), end_date=date(2026, 3, 10),
            target_count=10, status=status)

    def test_creator_can_open_empty_plan_and_edit_it(self):
        self.item.delete()
        for name in ('plan_detail', 'plan_edit'):
            self.assertEqual(self.client.get(reverse('training:' + name, args=[self.plan.pk])).status_code, 200)
        response = self.client.get(reverse('training:plans'))
        self.assertIn(self.plan, response.context['object_list'])

    def test_unrelated_plan_is_not_in_event_form_or_accessible(self):
        other = TrainingPlan.objects.create(
            name='خطة خارج النطاق', status=Statuses.APPROVED,
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
        foreign_item = TrainingPlanItem.objects.create(plan=other, program=self.program, title='بند آخر')
        response = self.client.get(reverse('training:event_create'))
        self.assertNotIn(foreign_item, response.context['form'].fields['plan_item'].queryset)
        response = self.client.post(reverse('training:event_create'), {
            'program': self.program.pk, 'name': 'اختراق نطاق', 'source': 'Plan',
            'plan_item': foreign_item.pk, 'delivery_type': 'Internal', 'delivery_mode': 'InPerson',
            'start_date': '2026-03-01', 'end_date': '2026-03-02', 'target_count': 1,
        })
        self.assertFormError(response.context['form'], 'plan_item',
                             response.context['form'].errors['plan_item'])
        self.assertFalse(TrainingEvent.objects.filter(name='اختراق نطاق').exists())
        self.assertEqual(self.client.get(reverse('training:plan_detail', args=[other.pk])).status_code, 403)

    def test_event_owner_without_org_has_consistent_list_and_detail_access(self):
        from .access import event_in_scope, scoped_events
        event = self.make_event()
        self.user.org_unit = None
        self.user.save()
        self.assertTrue(event_in_scope(self.user, event))
        self.assertIn(event, scoped_events(self.user))

    def test_supervisor_and_subunit_scope_agree_for_plan_list_and_detail(self):
        from .access import plan_in_scope, scoped_plans
        child = OrgUnit.objects.create(code='AUDIT-CHILD', name='وحدة فرعية', parent=self.unit)
        other = TrainingPlan.objects.create(name='خطة الفرع')
        item = TrainingPlanItem.objects.create(plan=other, title='بند الفرع')
        item.units.add(child)
        self.user.include_sub_units = True
        self.assertTrue(plan_in_scope(self.user, other))
        self.assertIn(other, scoped_plans(self.user))

    def test_submission_and_approval_reject_missing_program(self):
        self.item.program = None
        self.item.save()
        self.plan_action('submit')
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.DRAFT)
        self.plan.status = Statuses.PENDING_APPROVAL
        self.plan.save()
        self.plan_action('approve')
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.PENDING_APPROVAL)

    def test_need_item_without_allocations_cannot_be_submitted(self):
        self.item.source_type = 'Need'
        self.item.save()
        self.plan_action('submit')
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.DRAFT)

    def test_duplicate_preserves_structure_without_double_booking_needs(self):
        self.item.source_type = 'Need'
        self.item.save()
        PlanItemNeed.objects.create(plan_item=self.item, need=self.need, allocated_count=10)
        self.plan_action('duplicate')
        copied = TrainingPlan.objects.exclude(pk=self.plan.pk).get()
        self.assertEqual(copied.items.get().target_count, 0)
        self.assertFalse(copied.items.get().need_links.exists())
        self.assertEqual(self.need.plan_links.count(), 1)

    def test_plan_cannot_close_with_unfinished_event(self):
        self.plan.status = Statuses.IN_PROGRESS
        self.plan.save()
        event = self.make_event()
        event.plan_item = self.item
        event.save()
        self.plan_action('close')
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.IN_PROGRESS)
        event.status = Statuses.CLOSED
        event.save()
        self.plan_action('close')
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.CLOSED)

    def test_closed_event_cannot_be_cancelled(self):
        event = self.make_event(Statuses.CLOSED)
        response = self.client.get(reverse('training:event_detail', args=[event.pk]))
        self.assertFalse(response.context['can_edit_header'])
        self.assertNotContains(response, 'data-modal-open="event-cancel"')
        self.assertNotContains(response, f'href="{reverse("training:event_edit", args=[event.pk])}"')
        self.client.post(reverse('training:event_detail', args=[event.pk]), {
            'action': 'cancel', 'reason': 'اختبار'})
        event.refresh_from_db()
        self.assertEqual(event.status, Statuses.CLOSED)

    def test_fully_allocated_item_does_not_offer_another_event(self):
        self.plan.status = Statuses.APPROVED
        self.plan.save()
        event = self.make_event()
        event.plan_item = self.item
        event.save()
        response = self.client.get(reverse('training:plan_detail', args=[self.plan.pk]))
        self.assertContains(response, 'المستهدف موزع بالكامل')
        self.assertNotContains(response, f"{reverse('training:event_create')}?plan_item={self.item.pk}")
        event.status = Statuses.CANCELLED
        event.save()
        response = self.client.get(reverse('training:plan_detail', args=[self.plan.pk]))
        self.assertContains(response, f"{reverse('training:event_create')}?plan_item={self.item.pk}")

    def test_review_dialog_does_not_render_developer_comment(self):
        self.need.status = Statuses.NEED_PENDING_REVIEW
        self.need.save()
        response = self.client.get(reverse('training:need_detail', args=[self.need.pk]))
        self.assertContains(response, 'review-decision-form')
        self.assertNotContains(response, 'partial: review_decision_form.html')
        self.assertNotContains(response, 'متغيرات مطلوبة')

    def test_start_does_not_reactivate_cancelled_group(self):
        event = self.make_event(Statuses.CLOSED_NOMINATION)
        group = EventGroup.objects.create(
            event=event, name='ملغاة', start_date=event.start_date,
            end_date=event.end_date, status=Statuses.CANCELLED)
        self.client.post(reverse('training:event_detail', args=[event.pk]), {'action': 'start'})
        event.refresh_from_db()
        group.refresh_from_db()
        self.assertEqual(event.status, Statuses.CLOSED_NOMINATION)
        self.assertEqual(group.status, Statuses.CANCELLED)
        center = TrainingCenter.objects.create(name='مركز التنفيذ')
        hall = Hall.objects.create(center=center, name='قاعة', capacity=10)
        active = EventGroup.objects.create(event=event, name='جاهزة', capacity=10,
                                           start_date=event.start_date, end_date=event.end_date,
                                           center=center, hall=hall)
        EventDay.objects.create(group=active, date=event.start_date)
        unit = EventTargetUnit.objects.create(event=event, org_unit_code=self.unit.code, required_count=10)
        GroupTargetAllocation.objects.create(group=active, target_unit=unit, allocated_count=10)
        self.client.post(reverse('training:event_detail', args=[event.pk]), {'action': 'start'})
        event.refresh_from_db()
        active.refresh_from_db()
        group.refresh_from_db()
        self.assertEqual(active.status, Statuses.IN_PROGRESS)
        self.assertEqual(event.status, Statuses.IN_PROGRESS)
        self.assertEqual(group.status, Statuses.CANCELLED)

    def test_exceptional_event_change_must_cover_existing_groups(self):
        event = self.make_event(Statuses.APPROVED)
        EventGroup.objects.create(event=event, name='مجموعة',
                                  start_date=event.start_date, end_date=event.end_date)
        self.client.post(reverse('training:event_detail', args=[event.pk]), {
            'action': 'request-change', 'reason': 'تقليص', 'target_count': 10,
            'start_date': '2026-03-05', 'end_date': '2026-03-10'})
        self.assertFalse(event.change_requests.exists())

    def test_resubmit_cannot_bypass_required_need_data(self):
        self.need.status = Statuses.DRAFT
        self.need.skill_description = ''
        self.need.save()
        self.client.post(reverse('training:need_detail', args=[self.need.pk]), {'action': 'resubmit'})
        self.need.refresh_from_db()
        self.assertEqual(self.need.status, Statuses.DRAFT)

    def test_review_handles_malformed_program_and_category(self):
        self.need.status = Statuses.NEED_PENDING_REVIEW
        self.need.save()
        response = self.client.post(reverse('training:need_detail', args=[self.need.pk]), {
            'action': 'approve', 'category': 'invalid', 'program': 'invalid',
            'approved_count': '10', 'final_priority': 'High'})
        self.assertEqual(response.status_code, 302)
        self.need.refresh_from_db()
        self.assertEqual(self.need.status, Statuses.NEED_PENDING_REVIEW)


class TrainingEventMutationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(name='برنامج اختبار')
        cls.unit = OrgUnit.objects.create(code='GROUP-UNIT', name='وحدة المجموعة')
        cls.center = TrainingCenter.objects.create(name='مركز اختبار')
        cls.hall = Hall.objects.create(center=cls.center, name='قاعة 1', capacity=50)
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='حدث اختبار',
            start_date='2026-01-01', end_date='2026-01-02', target_count=100,
        )
        cls.viewer = make_user('viewer', make_role('Viewer', [Caps.PORTAL, Caps.TRAINING_VIEW]))
        cls.officer = make_user(
            'officer',
            make_role('EventOfficer', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_EVENTS]),
        )

    def url(self):
        return reverse('training:event_detail', args=[self.event.pk])

    def test_viewer_cannot_add_event_group(self):
        self.client.force_login(self.viewer)
        response = self.client.post(self.url(), {
            'action': 'add-group', 'name': 'مجموعة غير مسموحة',
            'start_date': '2026-01-01', 'end_date': '2026-01-02', 'capacity': 10,
        })
        self.assertEqual(response.status_code, 403)
        self.assertFalse(EventGroup.objects.filter(name='مجموعة غير مسموحة').exists())

    def test_event_officer_can_add_event_group(self):
        self.client.force_login(self.officer)
        response = self.client.post(self.url(), {
            'action': 'add-group', 'name': 'المجموعة الأولى',
            'start_date': '2026-01-01', 'end_date': '2026-01-02', 'capacity': 10,
            'center': self.center.pk, 'hall': self.hall.pk,
            'unit_count_GROUP-UNIT': 10,
        })
        self.assertIn(response.status_code, (200, 302))
        self.assertTrue(EventGroup.objects.filter(event=self.event, name='المجموعة الأولى').exists())

    def test_unknown_action_is_rejected(self):
        self.client.force_login(self.officer)
        response = self.client.post(self.url(), {'action': 'delete-everything'})
        self.assertEqual(response.status_code, 403)

    def test_event_officer_can_edit_and_delete_group(self):
        group = EventGroup.objects.create(
            event=self.event, name='مجموعة قابلة للتعديل',
            start_date='2026-01-01', end_date='2026-01-02', capacity=10,
            center=self.center, hall=self.hall,
        )
        self.client.force_login(self.officer)
        edit_url = reverse('training:event_item_edit', args=[self.event.pk, 'group', group.pk])
        response = self.client.get(edit_url)
        self.assertEqual(response.status_code, 200)
        response = self.client.post(edit_url, {
            'name': 'المجموعة بعد التعديل', 'start_date': '2026-01-01', 'end_date': '2026-01-02',
            'capacity': 12, 'center': self.center.pk, 'hall': self.hall.pk,
            'unit_count_GROUP-UNIT': 12,
        })
        self.assertEqual(response.status_code, 302)
        group.refresh_from_db()
        self.assertEqual(group.name, 'المجموعة بعد التعديل')
        self.assertEqual(group.capacity, 12)

        delete_url = reverse('training:event_item_delete', args=[self.event.pk, 'group', group.pk])
        response = self.client.post(delete_url)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EventGroup.objects.filter(pk=group.pk).exists())

    def test_viewer_cannot_edit_event_item(self):
        group = EventGroup.objects.create(
            event=self.event, name='مجموعة محمية',
            start_date='2026-01-01', end_date='2026-01-02', capacity=10,
        )
        self.client.force_login(self.viewer)
        url = reverse('training:event_item_edit', args=[self.event.pk, 'group', group.pk])
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_event_officer_can_link_and_unlink_evaluation(self):
        template = EvaluationTemplate.objects.create(
            name='نموذج تقييم معتمد', type='Program', audience='Trainee', status=Statuses.APPROVED,
        )
        self.client.force_login(self.officer)
        link_url = reverse('training:event_evaluation_link', args=[self.event.pk])
        response = self.client.post(link_url, {'template': template.pk, 'audience': 'Trainee', 'active': 'on'})
        self.assertEqual(response.status_code, 302)
        link = EventEvaluationLink.objects.get(event=self.event, template=template, audience='Trainee')
        unlink_url = reverse('training:event_evaluation_unlink', args=[self.event.pk, link.pk])
        self.assertEqual(self.client.post(unlink_url).status_code, 302)
        self.assertFalse(EventEvaluationLink.objects.filter(pk=link.pk).exists())

    def test_unapproved_evaluation_template_is_not_linked(self):
        template = EvaluationTemplate.objects.create(
            name='نموذج مسودة', type='Program', audience='Trainee', status=Statuses.DRAFT,
        )
        self.client.force_login(self.officer)
        response = self.client.post(
            reverse('training:event_evaluation_link', args=[self.event.pk]),
            {'template': template.pk, 'audience': 'Trainee'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(EventEvaluationLink.objects.filter(template=template).exists())

    def test_viewer_cannot_link_evaluation(self):
        template = EvaluationTemplate.objects.create(
            name='نموذج محمي', type='Program', audience='Trainee', status=Statuses.APPROVED,
        )
        self.client.force_login(self.viewer)
        response = self.client.post(
            reverse('training:event_evaluation_link', args=[self.event.pk]),
            {'template': template.pk}, 
        )
        self.assertEqual(response.status_code, 403)

    def test_item_from_another_event_is_not_reachable(self):
        other = TrainingEvent.objects.create(
            program=self.program, name='حدث آخر',
            start_date='2026-05-01', end_date='2026-05-02',
        )
        group = EventGroup.objects.create(
            event=other, name='مجموعة حدث آخر',
            start_date='2026-05-01', end_date='2026-05-02', capacity=10,
        )
        self.client.force_login(self.officer)
        url = reverse('training:event_item_edit', args=[self.event.pk, 'group', group.pk])
        self.assertEqual(self.client.get(url).status_code, 404)


class TrainingScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org_a = OrgUnit.objects.create(code='A', name='إدارة أ')
        cls.org_b = OrgUnit.objects.create(code='B', name='إدارة ب')
        cls.program = TrainingProgram.objects.create(name='برنامج النطاق')
        cls.event_a = TrainingEvent.objects.create(
            program=cls.program, name='حدث الإدارة أ', owner_file_number='100',
            start_date='2026-02-01', end_date='2026-02-03',
        )
        cls.event_b = TrainingEvent.objects.create(
            program=cls.program, name='حدث الإدارة ب', owner_file_number='200',
            start_date='2026-03-01', end_date='2026-03-03',
        )
        cls.group_a = EventGroup.objects.create(
            event=cls.event_a, name='مجموعة أ',
            start_date='2026-02-01', end_date='2026-02-03', capacity=10,
        )
        cls.group_b = EventGroup.objects.create(
            event=cls.event_b, name='مجموعة ب',
            start_date='2026-03-01', end_date='2026-03-03', capacity=10,
        )
        cls.test_a = AssessmentTest.objects.create(
            group=cls.group_a, name='اختبار أ', test_date='2026-02-03',
        )
        cls.test_b = AssessmentTest.objects.create(
            group=cls.group_b, name='اختبار ب', test_date='2026-03-03',
        )
        cls.cycle = NeedsSurveyCycle.objects.create(
            name='حصر 2026', target_year=2026, status=Statuses.OPEN,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        cls.need_a = TrainingNeed.objects.create(
            cycle=cls.cycle, org_unit_code='A', org_unit_name='إدارة أ', title='احتياج أ',
        )
        cls.need_b = TrainingNeed.objects.create(
            cycle=cls.cycle, org_unit_code='B', org_unit_name='إدارة ب', title='احتياج ب',
        )
        role = make_role(
            'OrgViewer',
            [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_ENTER],
            scope=Role.SCOPE_ORG,
        )
        cls.user = User.objects.create_user(
            username='org-user', password='Str0ngPass!2026',
            org_unit=cls.org_a, employee_file_number='100',
        )
        cls.user.roles.add(role)
        cls.survey_request = NeedsSurveyRequest.objects.create(cycle=cls.cycle)
        for code, name in (('A', 'إدارة أ'), ('B', 'إدارة ب')):
            NeedsSurveyUnit.objects.create(
                cycle=cls.cycle, request=cls.survey_request,
                org_unit_code=code, org_unit_name=name,
            )

    def setUp(self):
        self.client.force_login(self.user)

    def test_assessment_list_is_scoped_to_user_events(self):
        response = self.client.get(reverse('training:assessment'))
        names = [obj.name for obj in response.context['object_list']]
        self.assertIn('اختبار أ', names)
        self.assertNotIn('اختبار ب', names)

    def test_scores_of_out_of_scope_test_are_denied(self):
        self.assertEqual(
            self.client.get(reverse('training:scores', args=[self.test_b.pk])).status_code, 403)
        response = self.client.get(reverse('training:scores', args=[self.test_a.pk]), follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['workspace_section'], 'tests')
        self.assertEqual(response.context['selected_test'].pk, self.test_a.pk)

    def test_need_edit_respects_org_scope(self):
        self.assertEqual(
            self.client.get(reverse('training:need_edit', args=[self.need_a.pk])).status_code, 200)
        self.assertEqual(
            self.client.get(reverse('training:need_edit', args=[self.need_b.pk])).status_code, 404)


class NeedWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = OrgUnit.objects.create(code='NEED-ORG', name='وحدة الاحتياج')
        cls.cycle = NeedsSurveyCycle.objects.create(
            name='حصر الاحتياجات', target_year=2026, status=Statuses.OPEN,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        cls.request = NeedsSurveyRequest.objects.create(cycle=cls.cycle, title='طلب الاحتياجات')
        cls.unit = NeedsSurveyUnit.objects.create(
            cycle=cls.cycle, request=cls.request,
            org_unit_code=cls.org.code, org_unit_name=cls.org.name,
            assignee_username='need_enterer',
        )
        cls.enterer = make_user('need_enterer', make_role('NeedEnterer', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_ENTER,
        ]))
        cls.reviewer = make_user('need_reviewer', make_role('NeedReviewer', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_REVIEW,
        ]))
        cls.category = TrainingCategory.objects.create(name='تصنيف الاحتياج')

    def payload(self, **extra):
        data = {
            'survey_unit': self.unit.pk, 'title': 'احتياج اختبار',
            'source': 'Management', 'category': self.category.pk,
            'skill_description': 'مهارة احتياج الاختبار',
            'priority': 'Medium', 'target_count': 3, 'action': 'save',
        }
        data.update(extra)
        return data

    def test_save_draft_and_submit_set_distinct_states(self):
        self.client.force_login(self.enterer)
        response = self.client.post(reverse('training:need_create'), self.payload())
        self.assertEqual(response.status_code, 302)
        draft = TrainingNeed.objects.get(title='احتياج اختبار')
        self.assertEqual(draft.status, Statuses.DRAFT)
        self.assertIsNone(draft.submitted_at)
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, 'Pending')
        self.assertFalse(AuditLog.objects.filter(
            entity='NeedsSurveyRequest', entity_id=str(self.request.pk),
            action='SurveyRequestSubmitted',
        ).exists())

        response = self.client.post(reverse('training:need_create'), self.payload(
            title='احتياج مرسل', action='submit'))
        self.assertEqual(response.status_code, 302)
        sent = TrainingNeed.objects.get(title='احتياج مرسل')
        self.assertEqual(sent.status, Statuses.NEED_SENT)
        self.assertEqual(sent.submitted_by, self.enterer.username)
        self.assertIsNotNone(sent.submitted_at)

    def test_submit_requires_category_and_skill_but_draft_does_not(self):
        self.client.force_login(self.enterer)
        response = self.client.post(reverse('training:need_create'), self.payload(
            title='احتياج ناقص', category='', skill_description='', action='submit'))
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertIn('category', form.errors)
        self.assertIn('skill_description', form.errors)
        self.assertFalse(TrainingNeed.objects.filter(title='احتياج ناقص').exists())

        response = self.client.post(reverse('training:need_create'), self.payload(
            title='مسودة ناقصة', category='', skill_description='', action='save'))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(TrainingNeed.objects.filter(
            title='مسودة ناقصة', status=Statuses.DRAFT).exists())

    def test_need_form_uses_arabic_labels_and_matching_minimum(self):
        self.client.force_login(self.enterer)
        response = self.client.get(reverse('training:need_create'))
        form = response.context['form']
        self.assertEqual(form.fields['category'].label, 'تصنيف الاحتياج')
        self.assertEqual(form.fields['proposed_program'].label, 'البرنامج المقترح')
        self.assertEqual(form.fields['target_count'].widget.attrs['min'], 1)
        self.assertEqual(form.fields['skill_description'].widget.attrs['rows'], 3)
        self.assertEqual(form.fields['notes'].widget.attrs['rows'], 3)
        for name in ('attachment', 'employees', 'justification_reason', 'justification_text', 'required_outcome'):
            self.assertNotIn(name, form.fields)
        field_names = {field.name for field in TrainingNeed._meta.fields}
        self.assertNotIn('justification_reason', field_names)
        self.assertNotIn('justification_text', field_names)
        self.assertFalse(ReferenceItem.objects.filter(set='JustificationReason').exists())

    def test_need_update_preserves_other_removed_form_fields(self):
        need = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.org.code, org_unit_name=self.org.name,
            title='مسودة ببيانات قديمة', status=Statuses.DRAFT,
            draft_owner_username=self.enterer.username,
            required_outcome='نتيجة محفوظة',
            attachment='needs/2026/11/legacy.pdf',
        )
        employee = Employee.objects.create(file_number='NEED-EMP-1', full_name='موظف محفوظ')
        need.employees.add(employee)
        self.client.force_login(self.enterer)
        response = self.client.post(
            reverse('training:need_edit', args=[need.pk]),
            self.payload(title='مسودة معدلة', action='save'),
        )
        self.assertEqual(response.status_code, 302)
        need.refresh_from_db()
        self.assertEqual(need.title, 'مسودة معدلة')
        self.assertEqual(need.required_outcome, 'نتيجة محفوظة')
        self.assertEqual(need.attachment.name, 'needs/2026/11/legacy.pdf')
        self.assertEqual(list(need.employees.all()), [employee])

    def test_submitted_unit_rejects_crafted_create_post(self):
        self.request.status = 'Submitted'
        self.request.save(update_fields=['status'])
        self.client.force_login(self.enterer)
        response = self.client.post(reverse('training:need_create'), self.payload())
        self.assertEqual(response.status_code, 200)
        self.assertFalse(TrainingNeed.objects.filter(title='احتياج اختبار').exists())

    def test_sent_need_locks_only_after_request_submission(self):
        sent = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.org.code, org_unit_name=self.org.name,
            title='مرسل', status=Statuses.NEED_SENT, submitted_at=timezone.now(),
        )
        self.client.force_login(self.enterer)
        # الطلب ما زال مسودة — لم تصل الجهة بعد، فيظل الاحتياج قابلًا للتصحيح
        self.assertEqual(self.client.get(reverse('training:need_edit', args=[sent.pk])).status_code, 200)

        self.request.status = 'Submitted'
        self.request.save(update_fields=['status'])
        self.assertEqual(self.client.get(reverse('training:need_edit', args=[sent.pk])).status_code, 404)

        self.request.status = 'Returned'
        self.request.save(update_fields=['status'])
        self.assertEqual(self.client.get(reverse('training:need_edit', args=[sent.pk])).status_code, 200)

        draft = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.org.code, org_unit_name=self.org.name,
            title='مسودة مقفلة',
        )
        self.request.status = 'Submitted'
        self.request.save(update_fields=['status'])
        self.assertEqual(self.client.get(reverse('training:need_edit', args=[draft.pk])).status_code, 404)

    def test_training_return_after_manager_approval_resubmits_directly_to_review(self):
        self.request.status = 'Approved'
        self.request.save(update_fields=['status'])
        need = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.org.code, org_unit_name=self.org.name,
            title='احتياج معاد من التدريب', status=Statuses.NEED_PENDING_REVIEW,
            submitted_at=timezone.now(),
        )
        self.client.force_login(self.reviewer)
        response = self.client.post(reverse('training:need_detail', args=[need.pk]), {
            'action': 'return', 'reason': 'استكمال وصف المهارة',
        })
        self.assertEqual(response.status_code, 302)
        need.refresh_from_db()
        self.request.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_RETURNED)
        self.assertEqual(self.request.status, 'Approved')

        self.client.force_login(self.enterer)
        self.assertEqual(self.client.get(reverse('training:need_edit', args=[need.pk])).status_code, 200)
        response = self.client.post(
            reverse('training:need_edit', args=[need.pk]),
            self.payload(title='احتياج معاد من التدريب', action='submit'),
        )
        self.assertEqual(response.status_code, 302)
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_PENDING_REVIEW)
        self.assertTrue(Notification.objects.filter(
            user=self.reviewer, subject_type='TrainingNeed', subject_id=str(need.pk),
            title__startswith='مراجعة احتياج تدريبي:',
        ).exists())


class NeedReviewWorkspaceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = OrgUnit.objects.create(code='REVIEW-ORG', name='وحدة المراجعة')
        cls.other_org = OrgUnit.objects.create(code='OTHER-ORG', name='وحدة أخرى')
        cls.cycle = NeedsSurveyCycle.objects.create(
            name='حصر المراجعة', target_year=2026, status=Statuses.OPEN,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        cls.request = NeedsSurveyRequest.objects.create(cycle=cls.cycle, title='طلب المراجعة')
        cls.unit = NeedsSurveyUnit.objects.create(
            cycle=cls.cycle, request=cls.request,
            org_unit_code=cls.org.code, org_unit_name=cls.org.name,
            assignee_username='review_enterer',
        )
        cls.enterer = make_user('review_enterer', make_role('ReviewEnterer', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_ENTER,
        ]))
        cls.reviewer = make_user('workspace_reviewer', make_role('WorkspaceReviewer', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_REVIEW,
        ]))

    def make_need(self, title, status=Statuses.NEED_PENDING_REVIEW, **extra):
        data = {
            'cycle': self.cycle, 'org_unit_code': self.org.code,
            'org_unit_name': self.org.name, 'title': title, 'status': status,
            'target_count': 2,
        }
        data.update(extra)
        return TrainingNeed.objects.create(**data)

    def approve_payload(self, need, **overrides):
        category = need.category
        if category is None:
            category, _ = TrainingCategory.objects.get_or_create(
                name='تصنيف مراجعة')
        program = need.proposed_program
        if program is None:
            program, _ = TrainingProgram.objects.get_or_create(
                name='برنامج مراجعة',
                defaults={'category': category, 'status': Statuses.APPROVED})
        payload = {
            'category': category.pk, 'program': program.pk,
            'approved_count': '1', 'final_priority': 'Medium',
        }
        payload.update(overrides)
        return payload

    def make_unit(self, code, name):
        return NeedsSurveyUnit.objects.create(
            cycle=self.cycle, request=self.request, org_unit_code=code,
            org_unit_name=name, assignee_username=self.enterer.username,
        )

    def url(self, **params):
        return reverse('training:needs') + ('?' + '&'.join(
            f'{key}={value}' for key, value in params.items()) if params else '')

    def test_need_target_dropdown_uses_shared_component(self):
        self.make_unit('REVIEW-ORG-2', 'وحدة المراجعة الثانية')
        self.client.force_login(self.enterer)
        response = self.client.get(reverse('training:need_create'))
        field = response.context['form'].fields['survey_unit']
        self.assertEqual(field.widget.attrs.get('class'), 'select')
        self.assertEqual(list(field.choices)[0], ('', '— اختر الحصر —'))
        self.assertContains(response, 'name="survey_unit" class="select"')

    def test_my_needs_tasks_add_need_opens_unit_modal(self):
        self.client.force_login(self.enterer)
        response = self.client.get(reverse('training:my_needs_tasks'), {'unit': self.unit.pk})
        url = reverse('training:need_create') + f'?unit={self.unit.pk}'
        self.assertContains(response, 'data-form-modal')
        self.assertContains(response, f'data-url="{url}"')
        self.assertContains(response, f'data-modal-title="تسجيل احتياج — {self.unit.org_unit_name}"')

    def test_need_create_modal_locks_requested_unit(self):
        self.make_unit('REVIEW-ORG-2', 'وحدة المراجعة الثانية')
        self.client.force_login(self.enterer)
        response = self.client.get(reverse('training:need_create'), {
            'unit': self.unit.pk, 'modal': '1',
        })
        field = response.context['form'].fields['survey_unit']
        self.assertEqual([value for value, _label in field.choices], [self.unit.pk])
        self.assertEqual(response.context['locked_names'], ['survey_unit'])
        self.assertContains(response, f'type="hidden" name="survey_unit" value="{self.unit.pk}"')

    def test_need_create_requires_explicit_single_survey_unit(self):
        other = self.make_unit('REVIEW-ORG-2', 'وحدة المراجعة الثانية')
        self.client.force_login(self.enterer)
        payload = {
            'title': 'احتياج بدون حصر', 'source': 'Management',
            'priority': 'Medium',
            'target_count': 2, 'action': 'save',
        }
        response = self.client.post(reverse('training:need_create'), payload)
        self.assertEqual(response.status_code, 200)
        self.assertIn('survey_unit', response.context['form'].errors)

        response = self.client.post(reverse('training:need_create'), {
            **payload, 'survey_unit': [self.unit.pk, other.pk],
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn('survey_unit', response.context['form'].errors)
        self.assertFalse(TrainingNeed.objects.filter(title=payload['title']).exists())

    def test_need_create_rejects_unit_override_from_task_modal(self):
        other = self.make_unit('REVIEW-ORG-2', 'وحدة المراجعة الثانية')
        self.client.force_login(self.enterer)
        response = self.client.post(
            reverse('training:need_create') + f'?unit={self.unit.pk}&modal=1', {
                'survey_unit': other.pk, 'title': 'محاولة تغيير الحصر',
                'source': 'Management',
                'priority': 'Medium', 'target_count': 2, 'action': 'save',
            })
        self.assertEqual(response.status_code, 200)
        self.assertIn('survey_unit', response.context['form'].errors)
        self.assertFalse(TrainingNeed.objects.filter(title='محاولة تغيير الحصر').exists())

    def test_need_create_modal_returns_to_tasks_after_save(self):
        self.client.force_login(self.enterer)
        target = reverse('training:my_needs_tasks') + f'?unit={self.unit.pk}'
        category = TrainingCategory.objects.create(name='تصنيف النافذة')
        response = self.client.post(
            reverse('training:need_create') + f'?unit={self.unit.pk}&modal=1', {
                'survey_unit': self.unit.pk, 'title': 'احتياج من النافذة',
                'source': 'Management', 'category': category.pk,
                'skill_description': 'مهارة النافذة',
                'priority': 'Medium', 'target_count': 2, 'action': 'submit',
                'next': target,
            })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'ok': True, 'redirect': target})
        need = TrainingNeed.objects.get(title='احتياج من النافذة')
        self.assertEqual(need.status, Statuses.NEED_SENT)

    def test_need_create_rejects_unavailable_fixed_unit(self):
        self.request.status = 'Submitted'
        self.request.save(update_fields=['status'])
        self.client.force_login(self.enterer)
        response = self.client.get(reverse('training:need_create'), {'unit': self.unit.pk})
        self.assertEqual(response.status_code, 404)

    def test_review_dashboard_reports_real_scoped_progress(self):
        self.make_need('مرسل', priority='High', target_count=3)
        self.make_need('معاد', Statuses.NEED_RETURNED)
        self.make_need('معتمد', Statuses.APPROVED, approved_count=1)
        self.make_need('محوّل', Statuses.NEED_CONVERTED, target_count=5)
        self.make_need('مستبعد', Statuses.NEED_EXCLUDED)
        self.make_need('مسودة', Statuses.DRAFT)
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        stats = response.context['review_stats']
        self.assertEqual(stats['total'], 5)
        self.assertEqual(stats['reviewed'], 4)
        self.assertEqual(stats['pending'], 1)
        self.assertContains(response, 'مطلوب مراجعة')
        self.assertContains(response, 'تمت المراجعة')
        self.assertNotContains(response, 'data-dt-select-all')
        self.assertContains(response, 'data-order-handle')
        self.assertNotContains(response, 'data-order-up')
        self.assertNotContains(response, 'data-order-down')
        self.assertNotContains(response, 'review-orderbar')
        self.assertNotContains(response, 'مهام الحصر')
        self.assertNotContains(response, 'data-drop-action=')
        self.assertNotContains(response, 'data-record-group=')

    def test_needs_center_uses_clear_status_and_unified_terminology(self):
        self.make_need('مقبول', Statuses.APPROVED)
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url(tab='reviewed'))
        self.assertContains(response, 'مراجع ومقبول')
        self.assertNotContains(response, 'كل الاحتياجات')
        self.assertNotContains(response, 'سجل الاحتياجات')
        self.assertNotContains(response, 'معتمد من التدريب')
        self.assertNotContains(response, 'journey-nav')

    def test_review_tabs_separate_pending_and_reviewed_needs(self):
        sent = self.make_need('قيد المراجعة')
        self.make_need('جاهز', Statuses.APPROVED)
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url(tab='pending'))
        self.assertEqual(list(response.context['object_list']), [sent])
        self.assertEqual(response.context['review_tab'], 'pending')
        self.assertEqual(response.context['table_extra_params'], {'tab': 'pending'})
        self.assertEqual(response.context['table_reset_url'], self.url(tab='pending'))
        self.assertContains(response, 'name="tab" value="pending"')

        response = self.client.get(self.url(tab='reviewed'))
        self.assertEqual(response.context['review_tab'], 'reviewed')
        self.assertEqual(
            [need.status for need in response.context['object_list']],
            [Statuses.APPROVED],
        )
        self.assertContains(response, 'name="tab" value="reviewed"')

        response = self.client.get(self.url(tab='unknown'), follow=True)
        self.assertEqual(response.context['review_tab'], 'pending')

    def test_need_breadcrumbs_keep_full_chain_and_immediate_parent(self):
        need = self.make_need('احتياج مسار التنقل', Statuses.NEED_RETURNED)
        self.reviewer.roles.add(make_role('BreadcrumbReviewerEnterer', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_ENTER,
        ]))
        list_url = self.url(tab='pending')
        detail_url = reverse('training:need_detail', args=[need.pk])
        self.client.force_login(self.reviewer)
        response = self.client.get(detail_url, {'from': list_url})
        self.assertEqual(
            [crumb['label'] for crumb in response.context['breadcrumbs']][-2:],
            ['مراجعة الاحتياجات التدريبية', need.title],
        )
        self.assertEqual(response.context['breadcrumb_back']['url'], list_url)

        response = self.client.get(
            reverse('training:need_edit', args=[need.pk]), {'from': list_url})
        self.assertEqual(
            [crumb['label'] for crumb in response.context['breadcrumbs']][-3:],
            ['مراجعة الاحتياجات التدريبية', need.title, 'تعديل الاحتياج'],
        )
        self.assertEqual(response.context['breadcrumb_back']['url'], detail_url)
        self.assertEqual(response.context['back_url'], f'{detail_url}?{urlencode({"from": list_url})}')

    def test_review_menu_uses_clear_label_for_reviewers_only(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        items = [item for group in response.context['nav_groups'] for item in group['items']]
        labels = {item['label'] for item in items}
        self.assertIn('مراجعة الاحتياجات التدريبية', labels)
        self.assertNotIn('الاحتياجات التدريبية', labels)

        self.client.force_login(self.enterer)
        response = self.client.get(reverse('training:my_needs_tasks'))
        items = [item for group in response.context['nav_groups'] for item in group['items']]
        self.assertNotIn('مراجعة الاحتياجات التدريبية', {item['label'] for item in items})

    def test_review_order_persists_and_preserves_filters(self):
        first = self.make_need('الأول')
        second = self.make_need('الثاني')
        third = self.make_need('الثالث')
        self.client.force_login(self.reviewer)
        response = self.client.post(
            self.url(tab='pending', sort='code', dir='asc', page=2),
            {'action': 'reorder', 'review_order_ids': f'{first.pk},{second.pk},{third.pk}'},
        )
        self.assertRedirects(
            response, self.url(tab='pending', page=2),
            fetch_redirect_response=False,
        )
        for need, expected in ((first, 3), (second, 2), (third, 1)):
            need.refresh_from_db()
            self.assertEqual(need.review_order, expected)
        self.assertTrue(AuditLog.objects.filter(action='NeedReviewReordered').exists())

        response = self.client.get(self.url())
        self.assertEqual(
            [row['obj'].pk for row in response.context['table_rows']],
            [first.pk, second.pk, third.pk],
            str(response.context['object_list'].query),
        )

    def test_review_order_requires_reviewer_capability(self):
        first = self.make_need('الأول')
        second = self.make_need('الثاني')
        self.client.force_login(self.enterer)
        response = self.client.post(reverse('training:needs'), {
            'action': 'reorder', 'review_order_ids': f'{second.pk},{first.pk}',
        })
        self.assertEqual(response.status_code, 403)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.review_order, second.review_order), (0, 0))

    def test_review_order_rejects_out_of_scope_and_invalid_ids(self):
        role = make_role('OrderOrgReviewer', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_REVIEW,
        ], scope=Role.SCOPE_ORG)
        reviewer = User.objects.create_user(
            username='order_org_reviewer', password='Str0ngPass!2026', org_unit=self.org)
        reviewer.roles.add(role)
        inside = self.make_need('داخل الترتيب')
        outside = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.other_org.code,
            org_unit_name=self.other_org.name, title='خارج الترتيب',
            status=Statuses.NEED_PENDING_REVIEW,
        )
        self.client.force_login(reviewer)
        for raw_ids in (f'{outside.pk}', f'{inside.pk},{inside.pk}', 'abc', ''):
            with self.subTest(raw_ids=raw_ids):
                response = self.client.post(reverse('training:needs'), {
                    'action': 'reorder', 'review_order_ids': raw_ids,
                })
                self.assertEqual(response.status_code, 302)
                inside.refresh_from_db()
                outside.refresh_from_db()
                self.assertEqual((inside.review_order, outside.review_order), (0, 0))

    def test_new_need_appears_after_manually_ordered_needs(self):
        first = self.make_need('الأول')
        second = self.make_need('الثاني')
        self.client.force_login(self.reviewer)
        self.client.post(reverse('training:needs'), {
            'action': 'reorder',
            'review_order_ids': f'{first.pk},{second.pk}',
        })
        new_need = self.make_need('جديد')
        response = self.client.get(self.url())
        self.assertEqual(
            [row['obj'].pk for row in response.context['table_rows']],
            [first.pk, second.pk, new_need.pk],
        )

    def test_removed_bulk_review_does_not_change_needs_or_order(self):
        first = self.make_need('الأول')
        second = self.make_need('الثاني')
        self.client.force_login(self.reviewer)
        response = self.client.post(reverse('training:needs'), {
            'action': 'approve', 'need_ids': [first.pk, second.pk],
            'review_order_ids': f'{first.pk},{second.pk}', 'review_order_dirty': '1',
        })
        self.assertEqual(response.status_code, 403)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.review_order, second.review_order), (0, 0))
        self.assertEqual(
            (first.status, second.status),
            (Statuses.NEED_PENDING_REVIEW, Statuses.NEED_PENDING_REVIEW),
        )

    def test_review_table_offers_individual_review_only(self):
        self.make_need('قيد المراجعة')
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        self.assertNotContains(response, 'data-dt-select-all')
        self.assertNotContains(response, 'اعتماد المحدد')
        self.assertNotContains(response, 'data-drop-action=')
        self.assertNotContains(response, 'journey-nav')
        actions = response.context['table_rows'][0]['actions']
        self.assertEqual([action['label'] for action in actions], ['عرض', 'مراجعة'])
        self.assertEqual(actions[1]['modal_open'], f'review-need-{response.context["table_rows"][0]["obj"].pk}')
        self.assertContains(response, 'review-decision-form')

    def test_review_sorting_hides_manual_order_handles(self):
        self.make_need('مرتب')
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url(sort='code', dir='asc'))
        self.assertFalse(response.context['table_reorder'])
        self.assertNotContains(response, 'class="order-handle"')
        self.assertNotIn('manual_order_url', response.context)

    def test_need_detail_preserves_safe_return_context(self):
        need = self.make_need('تفاصيل المراجعة')
        self.client.force_login(self.reviewer)
        list_url = self.url(tab='pending')
        response = self.client.get(
            reverse('training:need_detail', args=[need.pk]), {'from': list_url})
        self.assertEqual(response.context['back_url'], list_url)
        self.assertEqual(response.context['back_label'], 'العودة إلى المراجعة')
        self.assertIn('from=', response.context['edit_url'])
        self.assertNotContains(response, 'journey-nav')

        response = self.client.get(
            reverse('training:need_detail', args=[need.pk]),
            {'from': 'https://example.com/external'},
        )
        self.assertEqual(response.context['back_url'], self.url())

    def test_reviewed_tab_offers_individual_undo_with_reason(self):
        approved = self.make_need('معتمد', Statuses.APPROVED, approved_count=1)
        returned = self.make_need('مرتجع', Statuses.NEED_RETURNED)
        inquiry = self.make_need('استفسار', Statuses.NEED_INQUIRY)
        excluded = self.make_need('مستبعد', Statuses.NEED_EXCLUDED)
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url(tab='reviewed'))
        self.assertContains(response, 'المعتمد 1')
        self.assertEqual(
            {need.pk for need in response.context['object_list']},
            {approved.pk, returned.pk, inquiry.pk, excluded.pk},
        )
        for need in (approved, returned, inquiry, excluded):
            self.assertContains(response, f'data-modal-open="undo-need-{need.pk}"')
            self.assertContains(response, f'data-modal="undo-need-{need.pk}"')
            self.assertContains(response, f'id="undo-reason-{need.pk}"')
            self.assertContains(response, f'name="need" value="{need.pk}"')
        self.assertNotContains(response, 'data-dt-select-all')
        self.assertNotContains(response, 'اعتماد المحدد')

    def test_review_screen_is_reviewer_only_and_has_two_review_tabs(self):
        self.client.force_login(self.enterer)
        self.assertEqual(self.client.get(reverse('training:needs')).status_code, 403)

        self.client.force_login(self.reviewer)
        response = self.client.get(reverse('training:needs'))
        self.assertEqual(response.context['page_title'], 'مراجعة الاحتياجات التدريبية')
        self.assertNotIn('active_tab', response.context)
        self.assertNotIn('tabs', response.context)
        self.assertContains(response, 'مطلوب مراجعة')
        self.assertContains(response, 'تمت المراجعة')
        self.assertNotContains(response, 'كل الاحتياجات')
        self.assertNotContains(response, 'مهام الحصر')

    def test_individual_undo_requires_reason_and_clears_review_result(self):
        need = self.make_need(
            'إعادة المراجعة', Statuses.APPROVED, approved_count=1,
            final_priority='High', reviewed_by='مراجع سابق',
            reviewed_at=timezone.now(), review_reason='قرار سابق',
        )
        self.client.force_login(self.reviewer)
        response = self.client.post(self.url(tab='reviewed'), {
            'action': 'undo-review-one', 'need': need.pk,
        })
        self.assertRedirects(response, self.url(tab='reviewed'))
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.APPROVED)

        response = self.client.post(self.url(tab='reviewed'), {
            'action': 'undo-review-one', 'need': need.pk, 'reason': 'مراجعة القرار',
        })
        self.assertRedirects(response, self.url(tab='reviewed'))
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_PENDING_REVIEW)
        self.assertEqual(need.review_reason, '')
        self.assertEqual(need.reviewed_by, '')
        self.assertIsNone(need.reviewed_at)
        self.assertIsNone(need.approved_count)
        self.assertEqual(need.final_priority, '')
        self.assertTrue(AuditLog.objects.filter(
            entity='TrainingNeed', entity_id=str(need.pk), action='NeedReviewUndone',
        ).exists())
        self.assertTrue(Notification.objects.filter(
            user=self.enterer, subject_type='TrainingNeed', subject_id=str(need.pk),
            title__startswith='التراجع عن مراجعة الاحتياج:',
        ).exists())

    def test_review_modal_shows_need_info_and_prefilled_decision_fields(self):
        program = TrainingProgram.objects.create(
            name='برنامج المراجعة', status=Statuses.APPROVED)
        need = self.make_need('احتياج بمودال', target_count=4, proposed_program=program)
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url(tab='pending'))
        modal = f'review-need-{need.pk}'
        self.assertContains(response, f'data-modal="{modal}"')
        self.assertContains(response, f'data-row-modal="{modal}"')
        self.assertContains(response, 'review-decision-form')
        self.assertContains(response, f'name="need" value="{need.pk}"')
        self.assertContains(response, f'value="{program.pk}" selected')
        self.assertContains(response, 'name="approved_count" min="1" max="4"')
        self.assertContains(response, 'name="decision" value="approve"')
        self.assertContains(response, 'name="decision" value="exclude"')

    def test_reviewed_row_opens_undo_modal_on_double_click(self):
        need = self.make_need(
            'احتياج تمت مراجعته', Statuses.APPROVED, approved_count=1,
            final_priority='High', reviewed_by='مراجع سابق',
            reviewed_at=timezone.now(), review_reason='قرار سابق',
        )
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url(tab='reviewed'))
        modal = f'undo-need-{need.pk}'
        self.assertContains(response, f'data-modal="{modal}"')
        self.assertContains(response, f'data-row-modal="{modal}"')

    def test_review_one_approve_applies_program_target_and_priority(self):
        old_program = TrainingProgram.objects.create(
            name='برنامج أول', status=Statuses.APPROVED)
        new_program = TrainingProgram.objects.create(
            name='برنامج ثانٍ', status=Statuses.APPROVED)
        need = self.make_need(
            'اعتماد من المودال', proposed_program=old_program, target_count=3)
        self.client.force_login(self.reviewer)
        response = self.client.post(self.url(tab='pending'), {
            'action': 'review-one', 'need': need.pk, 'decision': 'approve',
            **self.approve_payload(
                need, program=new_program.pk, target_count='5',
                final_priority='High', approved_count='4'),
        })
        self.assertRedirects(response, self.url(tab='pending'))
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.APPROVED)
        self.assertEqual(need.proposed_program, new_program)
        self.assertEqual(need.target_count, 5)
        self.assertEqual(need.final_priority, 'High')
        self.assertEqual(need.approved_count, 4)
        self.assertTrue(AuditLog.objects.filter(
            entity='TrainingNeed', entity_id=str(need.pk), action='NeedApprove',
        ).exists())

    def test_review_one_approve_can_change_category_with_matching_program(self):
        old_category = TrainingCategory.objects.create(name='تصنيف قديم')
        new_category = TrainingCategory.objects.create(name='تصنيف جديد')
        other_category = TrainingCategory.objects.create(name='تصنيف ثالث')
        old_program = TrainingProgram.objects.create(
            name='برنامج قديم', category=old_category, status=Statuses.APPROVED)
        new_program = TrainingProgram.objects.create(
            name='برنامج جديد', category=new_category, status=Statuses.APPROVED)
        TrainingProgram.objects.create(
            name='برنامج غير متوافق', category=other_category, status=Statuses.APPROVED)
        need = self.make_need(
            'تغيير التصنيف', category=old_category, proposed_program=old_program)
        self.client.force_login(self.reviewer)

        response = self.client.post(self.url(tab='pending'), {
            'action': 'review-one', 'need': need.pk, 'decision': 'approve',
            **self.approve_payload(need, category=new_category.pk,
                                   program=new_program.pk),
        })
        self.assertRedirects(response, self.url(tab='pending'))
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.APPROVED)
        self.assertEqual(need.category, new_category)
        self.assertEqual(need.proposed_program, new_program)

        mismatched = self.client.post(self.url(tab='reviewed'), {
            'action': 'undo-review-one', 'need': need.pk, 'reason': 'إعادة التصنيف',
        })
        self.assertRedirects(mismatched, self.url(tab='reviewed'))
        need.refresh_from_db()
        self.assertEqual(need.category, old_category)
        self.assertEqual(need.proposed_program, old_program)

    def test_review_one_rejects_program_outside_new_category(self):
        old_category = TrainingCategory.objects.create(name='تصنيف أساس')
        new_category = TrainingCategory.objects.create(name='تصنيف بديل')
        wrong_program = TrainingProgram.objects.create(
            name='برنامج تصنيف آخر', status=Statuses.APPROVED,
            category=TrainingCategory.objects.create(name='تصنيف رابع'))
        need = self.make_need('تعارض تصنيف', category=old_category)
        self.client.force_login(self.reviewer)
        response = self.client.post(self.url(tab='pending'), {
            'action': 'review-one', 'need': need.pk, 'decision': 'approve',
            **self.approve_payload(need, category=new_category.pk,
                                   program=wrong_program.pk),
        })
        self.assertRedirects(response, self.url(tab='pending'))
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_PENDING_REVIEW)
        self.assertEqual(need.category, old_category)
        self.assertIsNone(need.proposed_program)

    def test_review_one_return_requires_reason(self):
        need = self.make_need('إرجاع بدون سبب')
        self.client.force_login(self.reviewer)
        response = self.client.post(self.url(tab='pending'), {
            'action': 'review-one', 'need': need.pk, 'decision': 'return',
        })
        self.assertRedirects(response, self.url(tab='pending'))
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_PENDING_REVIEW)

    def test_review_one_rejects_unknown_decision_and_out_of_scope_need(self):
        need = self.make_need('قرار غير معروف')
        self.client.force_login(self.reviewer)
        response = self.client.post(self.url(tab='pending'), {
            'action': 'review-one', 'need': need.pk, 'decision': 'delete',
        })
        self.assertRedirects(response, self.url(tab='pending'))
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_PENDING_REVIEW)

    def test_undo_review_restores_program_and_target_from_snapshot(self):
        old_program = TrainingProgram.objects.create(
            name='برنامج قبل الاعتماد', status=Statuses.APPROVED)
        new_program = TrainingProgram.objects.create(
            name='برنامج بعد الاعتماد', status=Statuses.APPROVED)
        need = self.make_need(
            'استرجاع اللقطة', proposed_program=old_program, target_count=3)
        self.client.force_login(self.reviewer)
        self.client.post(self.url(tab='pending'), {
            'action': 'review-one', 'need': need.pk, 'decision': 'approve',
            **self.approve_payload(need, program=new_program.pk,
                                   target_count='7'),
        })
        need.refresh_from_db()
        self.assertEqual((need.proposed_program, need.target_count), (new_program, 7))

        self.client.post(self.url(tab='reviewed'), {
            'action': 'undo-review-one', 'need': need.pk, 'reason': 'إعادة النظر',
        })
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_PENDING_REVIEW)
        self.assertEqual(need.proposed_program, old_program)
        self.assertEqual(need.target_count, 3)
        self.assertEqual(need.review_snapshot, {})

    def test_plan_linked_need_cannot_be_undone(self):
        need = self.make_need('مرتبط بخطة', Statuses.APPROVED, approved_count=1)
        plan = TrainingPlan.objects.create(
            name='خطة حماية المراجعة', year=2026,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        item = TrainingPlanItem.objects.create(
            plan=plan, title='بند حماية المراجعة',
        )
        PlanItemNeed.objects.create(plan_item=item, need=need, allocated_count=1)
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url(tab='reviewed'))
        self.assertNotContains(response, f'data-modal-open="undo-need-{need.pk}"')
        self.assertNotContains(response, f'data-modal="undo-need-{need.pk}"')

        response = self.client.post(self.url(tab='reviewed'), {
            'action': 'undo-review-one', 'need': need.pk, 'reason': 'محاولة تراجع',
        })
        self.assertRedirects(response, self.url(tab='reviewed'))
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.APPROVED)

    def test_ajax_reorder_returns_json_and_persists_immediately(self):
        first = self.make_need('الأول')
        second = self.make_need('الثاني')
        self.client.force_login(self.reviewer)
        response = self.client.post(
            reverse('training:needs'),
            {'action': 'reorder', 'review_order_ids': f'{second.pk},{first.pk}'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'ok': True, 'error': ''})
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.review_order, second.review_order), (1, 2))

    def test_individual_undo_requires_reviewer_capability(self):
        need = self.make_need('محمي', Statuses.APPROVED, approved_count=1)
        self.client.force_login(self.enterer)
        response = self.client.post(reverse('training:needs'), {
            'action': 'undo-review-one', 'need': need.pk, 'reason': 'محاولة تراجع',
        })
        self.assertEqual(response.status_code, 403)
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.APPROVED)

    def test_individual_undo_skips_needs_outside_organizational_scope(self):
        role = make_role('OrgWorkspaceReviewer', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_REVIEW,
        ], scope=Role.SCOPE_ORG)
        reviewer = User.objects.create_user(
            username='org_workspace_reviewer', password='Str0ngPass!2026', org_unit=self.org)
        reviewer.roles.add(role)
        inside = self.make_need('داخل النطاق', Statuses.APPROVED, approved_count=1)
        outside = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.other_org.code,
            org_unit_name=self.other_org.name, title='خارج النطاق',
            status=Statuses.APPROVED, approved_count=1,
        )
        self.client.force_login(reviewer)
        self.client.post(reverse('training:needs'), {
            'action': 'undo-review-one', 'need': outside.pk, 'reason': 'محاولة تراجع',
        })
        inside.refresh_from_db()
        outside.refresh_from_db()
        self.assertEqual(inside.status, Statuses.APPROVED)
        self.assertEqual(outside.status, Statuses.APPROVED)

    def test_individual_undo_rejects_invalid_need_id(self):
        need = self.make_need('محفوظ', Statuses.APPROVED, approved_count=1)
        self.client.force_login(self.reviewer)
        for raw_id in ('abc', '', str(need.pk + 1000)):
            with self.subTest(raw_id=raw_id):
                response = self.client.post(reverse('training:needs'), {
                    'action': 'undo-review-one', 'need': raw_id, 'reason': 'مراجعة القرار',
                })
                self.assertRedirects(response, reverse('training:needs'))
                need.refresh_from_db()
                self.assertEqual(need.status, Statuses.APPROVED)

    def test_single_detail_review_uses_shared_validation(self):
        need = self.make_need('مراجعة تفصيلية', target_count=3)
        self.client.force_login(self.reviewer)
        self.client.post(reverse('training:need_detail', args=[need.pk]), {
            'action': 'approve',
            **self.approve_payload(need, approved_count='4'),
        })
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_PENDING_REVIEW)
        self.client.post(reverse('training:need_detail', args=[need.pk]), {
            'action': 'approve',
            **self.approve_payload(need, approved_count='2', final_priority='Low'),
        })
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.APPROVED)
        self.assertEqual(need.approved_count, 2)
        self.assertEqual(need.final_priority, 'Low')

    def test_training_reviewer_cannot_bypass_manager_approval(self):
        need = self.make_need('بانتظار الجهة', Statuses.NEED_SENT)
        self.client.force_login(self.reviewer)
        response = self.client.post(reverse('training:needs'), {
            'action': 'approve', 'need_ids': [need.pk],
        })
        self.assertEqual(response.status_code, 403)
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_SENT)

        response = self.client.post(reverse('training:need_detail', args=[need.pk]), {
            'action': 'approve', 'approved_count': '1',
        })
        self.assertEqual(response.status_code, 302)
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_SENT)

    def test_reviewer_can_change_program_target_and_priority_on_approval(self):
        category = TrainingCategory.objects.create(name='تصنيف المراجعة')
        program = TrainingProgram.objects.create(
            name='برنامج معتمد للمراجعة', category=category, status=Statuses.APPROVED)
        incompatible = TrainingCategory.objects.create(name='تصنيف آخر')
        TrainingProgram.objects.create(
            name='برنامج تصنيف آخر', category=incompatible, status=Statuses.APPROVED)
        need = self.make_need('تعديل قرار المراجعة', category=category, target_count=5)
        self.client.force_login(self.reviewer)
        response = self.client.post(reverse('training:need_detail', args=[need.pk]), {
            'action': 'approve', 'target_count': '4',
            **self.approve_payload(
                need, program=program.pk, approved_count='3',
                final_priority='High'),
        })
        self.assertEqual(response.status_code, 302)
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.APPROVED)
        self.assertEqual(need.proposed_program, program)
        self.assertEqual(need.target_count, 4)
        self.assertEqual(need.approved_count, 3)
        self.assertEqual(need.final_priority, 'High')

    def test_removed_group_action_and_routes_are_rejected(self):
        need = self.make_need('احتياج بدون تجميع', Statuses.APPROVED)
        self.client.force_login(self.reviewer)
        response = self.client.post(reverse('training:needs'), {
            'action': 'group', 'need_ids': [need.pk], 'planned_count': '1',
        })
        self.assertEqual(response.status_code, 403)
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.APPROVED)
        for route in ('need_groups', 'need_group_create', 'need_group_detail',
                      'need_group_edit', 'need_group_delete'):
            with self.subTest(route=route), self.assertRaises(NoReverseMatch):
                reverse(f'training:{route}', args=[1])
        self.assertNotIn('NeedGrouped', dict(TrainingNeed._meta.get_field('status').choices))
        self.assertFalse(hasattr(TrainingNeed, 'group'))

    def test_missing_data_tab_and_remediation_are_removed(self):
        missing = self.make_need('ناقص البيانات', Statuses.APPROVED)
        self.client.force_login(self.reviewer)

        response = self.client.get(self.url(tab='missing'), follow=True)

        self.assertEqual(response.context['review_tab'], 'pending')
        self.assertNotContains(response, '?tab=missing')
        self.assertNotContains(response, 'بيانات ناقصة')
        self.assertNotIn('missing', response.context['review_stats'])

        detail = self.client.get(reverse('training:need_detail', args=[missing.pk]))
        self.assertNotContains(detail, 'need-complete-data')
        self.assertNotContains(detail, 'data-modal="need-complete')


class PlanApprovalWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.planner = make_user(
            'planner',
            make_role('Planner', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_PLANS]),
        )
        cls.approver = make_user(
            'approver',
            make_role('Approver', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_APPROVE]),
        )
        cls.plan = TrainingPlan.objects.create(
            name='خطة 2026', year=2026, start_date='2026-01-01', end_date='2026-12-31',
        )
        program = TrainingProgram.objects.create(name='برنامج الخطة', status=Statuses.APPROVED)
        TrainingPlanItem.objects.create(
            plan=cls.plan, title='بند تدريبي', program=program,
            source_type='CentralInitiative', initiative_reason='تطوير المهارات')
        PlanItemInitiativeSettings.objects.create(
            plan_item=cls.plan.items.get(), target_count=1)

    def url(self):
        return reverse('training:plan_detail', args=[self.plan.pk])

    def test_cancelled_event_allows_plan_return_and_item_deletion(self):
        item = self.plan.items.get()
        event = TrainingEvent.objects.create(program=item.program, plan_item=item, name='ملغى',
            start_date='2026-08-01', end_date='2026-08-05', status=Statuses.CANCELLED)
        self.plan.status = Statuses.APPROVED
        self.plan.save(update_fields=['status'])
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'return', 'reason': 'إعادة تخطيط'})
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.RETURNED)
        self.assertTrue(self.plan.versions.exists())
        self.client.force_login(self.planner)
        response = self.client.get(self.url())
        self.assertContains(response, 'value="delete-item"')
        self.client.post(self.url(), {'action': 'delete-item', 'item': item.pk})
        self.assertFalse(TrainingPlanItem.objects.filter(pk=item.pk).exists())
        event.refresh_from_db()
        self.assertIsNone(event.plan_item_id)
        self.assertEqual(event.status, Statuses.CANCELLED)
        self.assertTrue(event.history.filter(from_status=Statuses.CANCELLED).exists())

    def test_active_event_blocks_plan_return(self):
        item = self.plan.items.get()
        TrainingEvent.objects.create(program=item.program, plan_item=item, name='نشط',
            start_date='2026-08-01', end_date='2026-08-05')
        self.plan.status = Statuses.APPROVED
        self.plan.save(update_fields=['status'])
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'return', 'reason': 'إعادة تخطيط'})
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.APPROVED)

    def test_submit_return_and_resubmit_cycle(self):
        self.client.force_login(self.planner)
        self.client.post(self.url(), {'action': 'submit'})
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.PENDING_APPROVAL)

        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'return', 'reason': 'الميزانية غير مكتملة'})
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.RETURNED)
        self.assertEqual(self.plan.return_reason, 'الميزانية غير مكتملة')

        self.client.force_login(self.planner)
        self.client.post(self.url(), {'action': 'submit'})
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.PENDING_APPROVAL)
        self.assertEqual(self.plan.return_reason, '')

    def test_return_requires_reason(self):
        TrainingPlan.objects.filter(pk=self.plan.pk).update(status=Statuses.PENDING_APPROVAL)
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'return'})
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.PENDING_APPROVAL)

    def test_planner_cannot_approve_plan(self):
        TrainingPlan.objects.filter(pk=self.plan.pk).update(status=Statuses.PENDING_APPROVAL)
        self.client.force_login(self.planner)
        response = self.client.post(self.url(), {'action': 'approve'})
        self.assertEqual(response.status_code, 403)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.PENDING_APPROVAL)

    def test_draft_plan_cannot_be_approved_directly(self):
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'approve'})
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.DRAFT)

    def test_plan_edit_modal_returns_fragment(self):
        self.client.force_login(self.planner)
        response = self.client.get(
            reverse('training:plan_edit', args=[self.plan.pk]) + '?modal=1')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-remote-form')
        self.assertNotContains(response, 'page-head')

    def test_duplicate_plan_creates_draft_copy(self):
        self.client.force_login(self.planner)
        response = self.client.post(self.url(), {'action': 'duplicate'})
        new_plan = TrainingPlan.objects.exclude(pk=self.plan.pk).get()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.url, reverse('training:plan_detail', args=[new_plan.pk]))
        self.assertEqual(new_plan.status, Statuses.DRAFT)
        self.assertEqual(new_plan.name, 'خطة 2026 — نسخة')
        self.assertEqual(new_plan.items.count(), 1)
        self.assertEqual(new_plan.items.first().title, 'بند تدريبي')

    def test_approved_plan_shows_versions_section(self):
        TrainingPlan.objects.filter(pk=self.plan.pk).update(status=Statuses.PENDING_APPROVAL)
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'approve'})
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.APPROVED)
        self.client.force_login(self.planner)
        response = self.client.get(self.url())
        self.assertContains(response, 'إصدارات الخطة')
        self.assertContains(response, '>v1<')

    def test_closed_plan_cannot_be_edited(self):
        TrainingPlan.objects.filter(pk=self.plan.pk).update(status=Statuses.CLOSED)
        self.client.force_login(self.planner)
        response = self.client.post(reverse('training:plan_edit', args=[self.plan.pk]), {
            'name': 'اسم معدل', 'year': 2026,
            'start_date': '2026-01-01', 'end_date': '2026-12-31',
        })
        self.assertEqual(response.status_code, 200)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.name, 'خطة 2026')
        self.assertEqual(self.plan.status, Statuses.CLOSED)

    def test_plan_breadcrumbs_keep_full_chain_and_immediate_parent(self):
        detail_url = self.url()
        self.client.force_login(self.planner)
        response = self.client.get(detail_url)
        self.assertEqual(
            [crumb['label'] for crumb in response.context['breadcrumbs']][-2:],
            ['الخطط التدريبية', self.plan.name],
        )
        self.assertEqual(response.context['breadcrumb_back']['url'], reverse('training:plans'))

        response = self.client.get(reverse('training:plan_edit', args=[self.plan.pk]))
        self.assertEqual(
            [crumb['label'] for crumb in response.context['breadcrumbs']][-3:],
            ['الخطط التدريبية', self.plan.name, 'تعديل الخطة'],
        )
        self.assertEqual(response.context['breadcrumb_back']['url'], detail_url)

        response = self.client.get(reverse('training:plan_create'))
        self.assertEqual(
            [crumb['label'] for crumb in response.context['breadcrumbs']][-2:],
            ['الخطط التدريبية', 'خطة تدريبية جديدة'],
        )
        self.assertEqual(response.context['breadcrumb_back']['url'], reverse('training:plans'))

    def test_item_cannot_be_added_after_submission(self):
        TrainingPlan.objects.filter(pk=self.plan.pk).update(status=Statuses.PENDING_APPROVAL)
        self.client.force_login(self.planner)
        self.client.post(self.url(), {
            'action': 'add-item', 'title': 'بند غير مسموح', 'target_count': 1, 'groups_count': 1,
        })
        self.assertFalse(
            TrainingPlanItem.objects.filter(plan=self.plan, title='بند غير مسموح').exists())

    def test_submit_requires_at_least_one_item(self):
        empty = TrainingPlan.objects.create(
            name='خطة فارغة', year=2027, start_date='2027-01-01', end_date='2027-12-31',
        )
        self.client.force_login(self.planner)
        self.client.post(reverse('training:plan_detail', args=[empty.pk]), {'action': 'submit'})
        empty.refresh_from_db()
        self.assertEqual(empty.status, Statuses.DRAFT)


class NeedPlanConversionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = OrgUnit.objects.create(code='PLAN-NEED-ORG', name='وحدة خطة الاحتياج')
        cls.category = TrainingCategory.objects.create(name='تصنيف خطة الاحتياج')
        cls.program = TrainingProgram.objects.create(
            name='برنامج الاحتياج', category=cls.category, status=Statuses.APPROVED)
        cls.cycle = NeedsSurveyCycle.objects.create(
            name='حصر خطة الاحتياج', target_year=2026, status=Statuses.OPEN,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        cls.request = NeedsSurveyRequest.objects.create(cycle=cls.cycle)
        cls.unit = NeedsSurveyUnit.objects.create(
            cycle=cls.cycle, request=cls.request,
            org_unit_code=cls.org.code, org_unit_name=cls.org.name,
        )
        cls.need = TrainingNeed.objects.create(
            cycle=cls.cycle, org_unit_code=cls.org.code, org_unit_name=cls.org.name,
            title='احتياج التحويل', status=Statuses.APPROVED, category=cls.category,
            proposed_program=cls.program, target_count=10, planned_count=6, approved_count=4,
        )
        cls.planner = make_user('need_planner', make_role('NeedPlanner', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_PLANS,
        ]))
        cls.approver = make_user('need_plan_approver', make_role('NeedPlanApprover', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_APPROVE,
        ]))

    def test_direct_conversion_links_need_and_updates_status_immediately(self):
        self.client.force_login(self.planner)
        response = self.client.post(reverse('training:need_detail', args=[self.need.pk]), {
            'action': 'convert',
        })
        self.assertEqual(response.status_code, 302)
        plan = TrainingPlan.objects.get(created_by=self.planner)
        link = PlanItemNeed.objects.get(need=self.need)
        self.assertEqual(plan.status, Statuses.DRAFT)
        self.assertEqual(link.plan_item.source_type, 'Need')
        self.assertEqual(link.allocated_count, 4)
        self.need.refresh_from_db()
        self.assertEqual(self.need.status, Statuses.NEED_CONVERTED)

        response = self.client.post(reverse('training:plan_detail', args=[plan.pk]), {
            'action': 'delete-item', 'item': link.plan_item_id,
        })
        self.assertEqual(response.status_code, 302)
        self.need.refresh_from_db()
        self.assertFalse(PlanItemNeed.objects.filter(need=self.need).exists())
        self.assertEqual(self.need.status, Statuses.APPROVED)

    def test_conversion_uses_training_year_instead_of_survey_window(self):
        self.client.force_login(self.planner)
        NeedsSurveyCycle.objects.filter(pk=self.cycle.pk).update(
            start_date='2025-09-01', end_date='2025-10-01')
        TrainingNeed.objects.filter(pk=self.need.pk).update(timing_from='2026-03-01', title='أ' * 200)
        self.client.post(reverse('training:need_detail', args=[self.need.pk]), {'action': 'convert'})
        plan = TrainingPlan.objects.get(created_by=self.planner)
        self.assertEqual((plan.start_date, plan.end_date), (date(2026, 3, 1), date(2026, 12, 31)))
        self.assertLessEqual(len(plan.name), 200)

    def test_direct_conversion_rechecks_program_and_unit(self):
        self.client.force_login(self.planner)
        url = reverse('training:need_detail', args=[self.need.pk])
        TrainingProgram.objects.filter(pk=self.program.pk).update(status=Statuses.DRAFT)
        self.client.post(url, {'action': 'convert'})
        self.assertFalse(self.need.plan_links.exists())
        TrainingProgram.objects.filter(pk=self.program.pk).update(status=Statuses.APPROVED)
        OrgUnit.objects.filter(pk=self.org.pk).update(is_active=False)
        self.client.post(url, {'action': 'convert'})
        self.assertFalse(TrainingPlan.objects.filter(created_by=self.planner).exists())

    def test_edit_rejects_removing_all_needs_from_need_item(self):
        plan = TrainingPlan.objects.create(
            name='خطة فك الربط', year=2026,
            start_date='2026-01-01', end_date='2026-12-31', created_by=self.planner,
        )
        item = TrainingPlanItem.objects.create(
            plan=plan, program=self.program, title='بند فك الربط', source_type='Need',
        )
        PlanItemNeed.objects.create(plan_item=item, need=self.need, allocated_count=4)
        self.need.sync_execution_status()
        self.client.force_login(self.planner)
        response = self.client.post(reverse('training:plan_detail', args=[plan.pk]), {
            'action': 'edit-item', 'item': item.pk, 'program': self.program.pk,
            'title': item.title, 'delivery_type': 'Internal', 'target_count': '1',
            'groups_count': '1', 'period_from': '2026-02-01', 'period_to': '2026-02-02',
            'priority': 'Medium', 'source_type': 'Need',
        })
        self.assertRedirects(response, reverse('training:plan_detail', args=[plan.pk]))
        self.assertTrue(
            PlanItemNeed.objects.filter(plan_item=item, need=self.need).exists())
        self.need.refresh_from_db()
        self.assertEqual(self.need.status, Statuses.NEED_CONVERTED)
        self.assertEqual(item.target_count, 4)

    def test_plan_item_model_allows_multiple_needs_with_individual_allocations(self):
        plan = TrainingPlan.objects.create(
            name='خطة احتياجات متعددة', year=2026,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        item = TrainingPlanItem.objects.create(plan=plan, title='بند واحد')
        other = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.org.code, org_unit_name=self.org.name,
            title='احتياج ثانٍ', status=Statuses.APPROVED, target_count=2,
            category=self.category, proposed_program=self.program,
        )
        PlanItemNeed.objects.create(plan_item=item, need=self.need, allocated_count=2)
        PlanItemNeed.objects.create(plan_item=item, need=other, allocated_count=2)

        self.assertEqual(item.needs.count(), 2)
        self.assertEqual(
            dict(item.need_links.values_list('need_id', 'allocated_count')),
            {self.need.pk: 2, other.pk: 2},
        )

    def test_plan_item_view_accepts_multiple_need_allocations(self):
        other = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.org.code, org_unit_name=self.org.name,
            title='احتياج إضافي', status=Statuses.APPROVED, target_count=2,
            category=self.category, proposed_program=self.program,
        )
        plan = TrainingPlan.objects.create(
            name='خطة بدون تجميع', year=2026,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        self.client.force_login(self.planner)
        response = self.client.post(reverse('training:plan_detail', args=[plan.pk]), {
            'action': 'add-item', 'program': self.program.pk, 'title': 'بند متعدد الاحتياجات',
            'delivery_type': 'Internal', 'target_count': '4', 'groups_count': '1',
            'priority': 'Medium', 'source_type': 'Need',
            'need': [self.need.pk, other.pk],
            f'alloc_{self.need.pk}': '2', f'alloc_{other.pk}': '2',
            'unit_codes': json.dumps([self.org.code]),
        })
        self.assertRedirects(response, reverse('training:plan_detail', args=[plan.pk]))
        item = TrainingPlanItem.objects.get(plan=plan, title='بند متعدد الاحتياجات')
        self.assertEqual(
            dict(item.need_links.values_list('need_id', 'allocated_count')),
            {self.need.pk: 2, other.pk: 2},
        )
        detail = self.client.get(reverse('training:plan_detail', args=[plan.pk]))
        row = detail.context['items'][0]
        self.assertCountEqual(
            [(link['need'].pk, link['allocated_count']) for link in row['need_links']],
            [(self.need.pk, 2), (other.pk, 2)],
        )
        self.assertEqual(
            json.loads(row['edit_json'])['needs'],
            {str(self.need.pk): 2, str(other.pk): 2},
        )

    def test_plan_screens_link_ready_needs_and_expose_add_item_action(self):
        plan = TrainingPlan.objects.create(
            name='خطة جاهزة للاحتياجات', year=2026,
            start_date='2026-01-01', end_date='2026-12-31', created_by=self.planner,
        )
        item = TrainingPlanItem.objects.create(
            plan=plan, program=self.program, title='بند مرتبط',
            source_type='Need',
        )
        PlanItemNeed.objects.create(plan_item=item, need=self.need, allocated_count=2)
        self.client.force_login(self.planner)

        response = self.client.get(reverse('training:plans'))
        self.assertEqual(response.context['ready_needs_url'],
                         reverse('training:needs') + '?tab=reviewed&f_status=Approved')
        self.assertContains(response, 'الاحتياجات الجاهزة')
        self.assertNotContains(response, 'journey-nav')

        response = self.client.get(reverse('training:plan_detail', args=[plan.pk]))
        self.assertContains(response, 'data-modal-open="plan-item"')
        self.assertNotContains(response, 'الاحتياجات الجاهزة')
        self.assertContains(
            response,
            f'href="{reverse("training:need_detail", args=[self.need.pk])}?from=',
        )
        self.assertEqual(response.context['items'][0]['need_links'][0]['need'], self.need)
        self.assertNotContains(response, 'journey-nav')

    def test_group_removal_data_migration_preserves_multi_need_links(self):
        plan = TrainingPlan.objects.create(
            name='خطة قبل حذف التجميع', year=2026,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        item = TrainingPlanItem.objects.create(
            plan=plan, title='بند قبل الهجرة', source_type='NeedGroup',
        )
        other = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.org.code, org_unit_name=self.org.name,
            title='احتياج الهجرة', status=Statuses.APPROVED, target_count=2,
        )
        PlanItemNeed.objects.create(plan_item=item, need=self.need, allocated_count=2)
        PlanItemNeed.objects.create(plan_item=item, need=other, allocated_count=2)
        TrainingNeed.objects.filter(pk=self.need.pk).update(status='NeedGrouped')
        group_notification = Notification.objects.create(
            user=self.planner, title='إشعار مجموعة قديم', subject_type='NeedGroup',
            url='/training/need-groups/1/',
        )
        group_audit = AuditLog.objects.create(
            action='NeedGroupCreated', module='training', entity='NeedGroup',
            path='/training/need-groups/',
        )
        kept_notification = Notification.objects.create(
            user=self.planner, title='إشعار احتياج', subject_type='TrainingNeed',
            subject_id=str(self.need.pk),
        )

        migration = import_module('training.migrations.0028_remove_need_grouping')
        migration.remove_need_grouping_data(apps, None)

        item.refresh_from_db()
        self.need.refresh_from_db()
        self.assertEqual(item.source_type, 'Need')
        self.assertEqual(self.need.status, Statuses.APPROVED)
        self.assertEqual(
            dict(item.need_links.values_list('need_id', 'allocated_count')),
            {self.need.pk: 2, other.pk: 2},
        )
        self.assertFalse(Notification.objects.filter(pk=group_notification.pk).exists())
        self.assertFalse(AuditLog.objects.filter(pk=group_audit.pk).exists())
        self.assertTrue(Notification.objects.filter(pk=kept_notification.pk).exists())

    def test_orphan_need_repair_migration_converts_to_central_initiative(self):
        plan = TrainingPlan.objects.create(
            name='خطة إصلاح البنود اليتيمة', year=2026,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        item = TrainingPlanItem.objects.create(
            plan=plan, program=self.program, title='بند بلا احتياج', source_type='Need',
        )
        TrainingEvent.objects.create(
            program=self.program, plan_item=item, name='حدث البند اليتيم',
            start_date='2026-03-05', end_date='2026-03-06', target_count=12,
            delivery_type='External',
        )

        migration = import_module('training.migrations.0035_repair_orphan_need_plan_items')
        migration.repair_orphan_need_items(apps, None)

        item.refresh_from_db()
        settings = item.initiative_settings
        self.assertEqual(item.source_type, 'CentralInitiative')
        self.assertTrue(item.initiative_reason)
        self.assertEqual(settings.target_count, 12)
        self.assertEqual(settings.delivery_type, 'External')
        self.assertEqual(settings.groups_count, 1)
        self.assertEqual(settings.priority, 'Medium')

    def test_one_need_can_be_allocated_across_multiple_items_within_cap(self):
        first_plan = TrainingPlan.objects.create(
            name='الخطة الأولى', year=2026,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        second_plan = TrainingPlan.objects.create(
            name='الخطة الثانية', year=2026,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        first_item = TrainingPlanItem.objects.create(
            plan=first_plan, title='بند أول')
        second_item = TrainingPlanItem.objects.create(
            plan=second_plan, title='بند ثان')
        PlanItemNeed.objects.create(plan_item=first_item, need=self.need, allocated_count=2)
        PlanItemNeed.objects.create(plan_item=second_item, need=self.need, allocated_count=2)

        self.assertEqual(self.need.plan_links.count(), 2)
        self.assertEqual(sum(self.need.plan_links.values_list('allocated_count', flat=True)), 4)
        self.need.sync_execution_status()
        self.need.refresh_from_db()
        self.assertEqual(self.need.status, Statuses.NEED_CONVERTED)

    def test_plan_approval_rejects_total_over_allocation(self):
        first = TrainingPlan.objects.create(
            name='الخطة الأولى', year=2026, start_date='2026-01-01', end_date='2026-12-31',
        )
        second = TrainingPlan.objects.create(
            name='الخطة الثانية', year=2026, start_date='2026-01-01', end_date='2026-12-31',
            status=Statuses.PENDING_APPROVAL,
        )
        first_item = TrainingPlanItem.objects.create(plan=first, title='بند أول')
        second_item = TrainingPlanItem.objects.create(plan=second, title='بند ثان')
        PlanItemNeed.objects.create(plan_item=first_item, need=self.need, allocated_count=3)
        PlanItemNeed.objects.create(plan_item=second_item, need=self.need, allocated_count=2)

        self.client.force_login(self.approver)
        self.client.post(reverse('training:plan_detail', args=[second.pk]), {'action': 'approve'})
        second.refresh_from_db()
        self.need.refresh_from_db()
        self.assertEqual(second.status, Statuses.PENDING_APPROVAL)
        self.assertEqual(self.need.status, Statuses.APPROVED)

    def test_plan_approval_rejects_unapproved_need(self):
        self.need.status = Statuses.DRAFT
        self.need.save(update_fields=['status'])
        plan = TrainingPlan.objects.create(
            name='خطة غير صالحة', year=2026, start_date='2026-01-01', end_date='2026-12-31',
            status=Statuses.PENDING_APPROVAL,
        )
        item = TrainingPlanItem.objects.create(plan=plan, title='بند')
        PlanItemNeed.objects.create(plan_item=item, need=self.need, allocated_count=1)
        self.client.force_login(self.approver)
        self.client.post(reverse('training:plan_detail', args=[plan.pk]), {'action': 'approve'})
        plan.refresh_from_db()
        self.assertEqual(plan.status, Statuses.PENDING_APPROVAL)

    def test_allocation_cap_uses_explicit_zero_and_precedence(self):
        self.assertEqual(self.need.allocation_cap, 4)
        self.need.approved_count = None
        self.assertEqual(self.need.allocation_cap, 6)
        self.need.planned_count = None
        self.assertEqual(self.need.allocation_cap, 10)
        self.need.planned_count = 6
        self.need.approved_count = 0
        self.assertEqual(self.need.allocation_cap, 0)

    def test_org_scoped_planner_cannot_link_an_out_of_scope_need(self):
        org_b = OrgUnit.objects.create(code='PLAN-NEED-ORG-B', name='وحدة ب')
        need_b = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=org_b.code, org_unit_name=org_b.name,
            title='احتياج خارج النطاق', status=Statuses.APPROVED,
            proposed_program=self.program, target_count=2,
        )
        user = User.objects.create_user(
            username='org_need_planner', password='Str0ngPass!2026', org_unit=self.org,
        )
        user.roles.add(make_role('OrgNeedPlanner', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_PLANS,
        ], scope=Role.SCOPE_ORG))
        plan = TrainingPlan.objects.create(
            name='خطة الوحدة', year=2026,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        scoped_item = TrainingPlanItem.objects.create(
            plan=plan, title='بند داخل النطاق',
        )
        scoped_item.units.add(self.org)

        self.client.force_login(user)
        response = self.client.post(reverse('training:plan_detail', args=[plan.pk]), {
            'action': 'add-item', 'program': self.program.pk, 'title': 'بند خارج النطاق',
            'delivery_type': 'Internal', 'target_count': '1', 'groups_count': '1',
            'priority': 'Medium', 'source_type': 'Need', f'alloc_{need_b.pk}': '1',
            'need': need_b.pk, 'unit_codes': json.dumps([org_b.code]),
        })
        self.assertRedirects(response, reverse('training:plan_detail', args=[plan.pk]))
        self.assertFalse(TrainingPlanItem.objects.filter(plan=plan, title='بند خارج النطاق').exists())
        self.assertFalse(PlanItemNeed.objects.filter(need=need_b).exists())


class PlanComposerTests(TestCase):
    """مساحة تكوين الخطة: لوحة الاحتياجات، الترتيب، والربط من الاحتياج."""

    @classmethod
    def setUpTestData(cls):
        cls.org = OrgUnit.objects.create(code='COMPOSER-ORG', name='وحدة تكوين الخطة')
        cls.category = TrainingCategory.objects.create(name='تصنيف تكوين الخطة')
        cls.program = TrainingProgram.objects.create(
            name='برنامج تكوين الخطة', category=cls.category, status=Statuses.APPROVED)
        cls.cycle = NeedsSurveyCycle.objects.create(
            name='حصر تكوين الخطة', target_year=2026, status=Statuses.OPEN,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        cls.request = NeedsSurveyRequest.objects.create(cycle=cls.cycle)
        NeedsSurveyUnit.objects.create(
            cycle=cls.cycle, request=cls.request,
            org_unit_code=cls.org.code, org_unit_name=cls.org.name,
        )
        cls.need = TrainingNeed.objects.create(
            cycle=cls.cycle, org_unit_code=cls.org.code, org_unit_name=cls.org.name,
            title='احتياج تكوين الخطة', status=Statuses.APPROVED,
            category=cls.category, proposed_program=cls.program, target_count=10,
        )
        cls.planner = make_user('composer_planner', make_role('ComposerPlanner', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_PLANS,
        ]))
        cls.plan = TrainingPlan.objects.create(
            name='خطة تكوين', year=2026,
            start_date='2026-01-01', end_date='2026-12-31', created_by=cls.planner,
        )

    def url(self):
        return reverse('training:plan_detail', args=[self.plan.pk])

    def make_item(self, title, sort_order):
        return TrainingPlanItem.objects.create(
            plan=self.plan, program=self.program, title=title,
            sort_order=sort_order, source_type='Need',
        )

    def test_detail_exposes_composer_board_and_need_pool(self):
        self.make_item('بند أول', 1)
        self.client.force_login(self.planner)

        response = self.client.get(self.url())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-items-board')
        self.assertContains(response, 'data-pool-list')
        self.assertContains(response, 'data-plan-editable="1"')
        self.assertContains(response, self.need.code)
        cards = {card['need'].pk: card for card in response.context['need_pool']}
        self.assertIn(self.need.pk, cards)
        self.assertEqual(cards[self.need.pk]['remaining'], 10)
        self.assertFalse(cards[self.need.pk]['linked'])
        self.assertEqual(response.context['pool_stats']['total'], 1)

    def test_need_pool_remaining_reflects_allocations(self):
        item = self.make_item('بند مخصص', 1)
        PlanItemNeed.objects.create(plan_item=item, need=self.need, allocated_count=3)
        self.client.force_login(self.planner)

        response = self.client.get(self.url())

        card = next(c for c in response.context['need_pool'] if c['need'].pk == self.need.pk)
        self.assertEqual(card['allocated'], 3)
        self.assertEqual(card['plan_allocated'], 3)
        self.assertEqual(card['remaining'], 7)
        self.assertTrue(card['linked'])
        self.assertEqual(response.context['pool_stats']['allocated'], 3)

    def test_add_item_from_need_allocates_and_appends_to_end(self):
        self.make_item('بند قائم', 7)
        self.client.force_login(self.planner)

        response = self.client.post(self.url(), {
            'action': 'add-item', 'program': self.program.pk, 'title': 'بند من الاحتياج',
            'delivery_type': 'Internal', 'target_count': '4', 'groups_count': '1',
            'priority': 'Medium', 'source_type': 'Need',
            'need': self.need.pk, f'alloc_{self.need.pk}': '4',
            'unit_codes': json.dumps([self.org.code]),
        })

        self.assertRedirects(response, self.url())
        item = TrainingPlanItem.objects.get(plan=self.plan, title='بند من الاحتياج')
        self.assertEqual(item.sort_order, 8)
        self.assertEqual(
            dict(item.need_links.values_list('need_id', 'allocated_count')),
            {self.need.pk: 4},
        )
        self.need.refresh_from_db()
        self.assertEqual(self.need.status, Statuses.NEED_CONVERTED)

    def test_need_item_values_are_derived_instead_of_reentered(self):
        self.need.priority = 'Low'
        self.need.final_priority = 'High'
        self.need.save(update_fields=['priority', 'final_priority'])
        self.client.force_login(self.planner)

        response = self.client.post(self.url(), {
            'action': 'add-item', 'title': 'بند بقيم مشتقة',
            'delivery_type': 'External', 'target_count': '99', 'groups_count': '9',
            'priority': 'Low', 'source_type': 'Need',
            'need': self.need.pk, f'alloc_{self.need.pk}': '3',
            'unit_codes': json.dumps(['INVALID']),
        })

        self.assertRedirects(response, self.url())
        item = TrainingPlanItem.objects.get(plan=self.plan, title='بند بقيم مشتقة')
        self.assertEqual(item.target_count, 3)
        self.assertEqual(item.groups_count, 0)
        self.assertEqual(item.priority, 'High')
        self.assertEqual(item.delivery_type, 'Internal')
        self.assertEqual(list(item.units.values_list('code', flat=True)), [self.org.code])
        self.assertFalse({
            'target_count', 'groups_count', 'delivery_type', 'priority',
        } & {field.name for field in TrainingPlanItem._meta.fields})
        self.plan.status = Statuses.APPROVED
        self.plan.save(update_fields=['status'])
        self.assertIsNone(item.validate_event_allocation(
            3, date(2026, 3, 5), date(2026, 3, 6), 'External', self.program,
            allow_duplicate=True))

    def test_central_initiative_inputs_are_kept_separate(self):
        program = TrainingProgram.objects.create(
            name='برنامج المبادرة المركزية', status=Statuses.APPROVED,
            allowed_delivery_type='External',
        )
        self.client.force_login(self.planner)

        response = self.client.post(self.url(), {
            'action': 'add-item', 'source_type': 'CentralInitiative',
            'title': 'مبادرة مركزية', 'program': program.pk,
            'initiative_reason': 'مبادرة مستقلة', 'delivery_type': 'External',
            'priority': 'High', 'target_count': '8', 'groups_count': '2',
            'unit_codes': json.dumps([self.org.code]),
        })

        self.assertRedirects(response, self.url())
        item = TrainingPlanItem.objects.get(plan=self.plan, title='مبادرة مركزية')
        settings = item.initiative_settings
        self.assertEqual(
            (settings.delivery_type, settings.priority, settings.target_count, settings.groups_count),
            ('External', 'High', 8, 2),
        )
        self.assertEqual(item.target_count, 8)
        self.assertEqual(item.groups_count, 2)

    def test_need_item_group_count_comes_from_active_execution(self):
        item = self.make_item('بند مجموعاته تنفيذية', 1)
        event = TrainingEvent.objects.create(
            program=self.program, plan_item=item, name='حدث للمجموعات',
            start_date='2026-03-05', end_date='2026-03-06', target_count=4,
        )
        EventGroup.objects.create(
            event=event, name='مجموعة فعالة', start_date=event.start_date,
            end_date=event.end_date)
        EventGroup.objects.create(
            event=event, name='مجموعة ملغاة', start_date=event.start_date,
            end_date=event.end_date, status=Statuses.CANCELLED)
        cancelled_event = TrainingEvent.objects.create(
            program=self.program, plan_item=item, name='حدث ملغى',
            start_date='2026-03-07', end_date='2026-03-08', target_count=4,
            status=Statuses.CANCELLED,
        )
        EventGroup.objects.create(
            event=cancelled_event, name='مجموعة بحدث ملغى',
            start_date=cancelled_event.start_date, end_date=cancelled_event.end_date)

        self.assertEqual(TrainingPlanItem.execution_metrics([item])[item.pk]['groups'], 1)
        self.assertEqual(item.groups_count, 1)

    def test_need_snapshots_store_allocations_not_derived_values(self):
        from .views.plans import snapshot_plan

        item = self.make_item('بند من الاحتياج', 1)
        PlanItemNeed.objects.create(plan_item=item, need=self.need, allocated_count=3)
        self.plan.refresh_from_db()

        version = snapshot_plan(self.plan, 'اختبار')
        saved_item = version.snapshot['items'][0]

        self.assertEqual(saved_item['needs'][0]['allocated'], 3)
        self.assertFalse({
            'target_count', 'groups_count', 'delivery_type', 'priority',
        } & set(saved_item))

    def test_add_item_rejects_needs_from_different_categories(self):
        other_category = TrainingCategory.objects.create(name='تصنيف مختلف للخطة')
        other_program = TrainingProgram.objects.create(
            name='برنامج تصنيف مختلف', category=other_category, status=Statuses.APPROVED)
        other = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.org.code, org_unit_name=self.org.name,
            title='احتياج تصنيف مختلف', status=Statuses.APPROVED, target_count=2,
            category=other_category, proposed_program=other_program,
        )
        self.client.force_login(self.planner)

        response = self.client.post(self.url(), {
            'action': 'add-item', 'program': self.program.pk, 'title': 'بند مختلط',
            'delivery_type': 'Internal', 'target_count': '4', 'groups_count': '1',
            'priority': 'Medium', 'source_type': 'Need',
            'need': [self.need.pk, other.pk],
            f'alloc_{self.need.pk}': '2', f'alloc_{other.pk}': '2',
            'unit_codes': json.dumps([self.org.code]),
        })

        self.assertRedirects(response, self.url())
        self.assertFalse(TrainingPlanItem.objects.filter(plan=self.plan, title='بند مختلط').exists())

    def test_add_item_rejects_needs_from_different_programs(self):
        other_program = TrainingProgram.objects.create(
            name='برنامج مختلف للخطة', category=self.category, status=Statuses.APPROVED)
        other = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.org.code, org_unit_name=self.org.name,
            title='احتياج برنامج مختلف', status=Statuses.APPROVED, target_count=2,
            category=self.category, proposed_program=other_program,
        )
        self.client.force_login(self.planner)

        self.client.post(self.url(), {
            'action': 'add-item', 'program': self.program.pk, 'title': 'بند برامج مختلطة',
            'delivery_type': 'Internal', 'target_count': '4', 'groups_count': '1',
            'priority': 'Medium', 'source_type': 'Need',
            'need': [self.need.pk, other.pk],
            f'alloc_{self.need.pk}': '2', f'alloc_{other.pk}': '2',
            'unit_codes': json.dumps([self.org.code]),
        })

        self.assertFalse(
            TrainingPlanItem.objects.filter(plan=self.plan, title='بند برامج مختلطة').exists())

    def test_add_item_rejects_needs_with_missing_category_or_program(self):
        missing = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.org.code, org_unit_name=self.org.name,
            title='احتياج بلا بيانات', status=Statuses.APPROVED, target_count=2,
        )
        self.client.force_login(self.planner)

        self.client.post(self.url(), {
            'action': 'add-item', 'program': self.program.pk, 'title': 'بند ببيانات ناقصة',
            'delivery_type': 'Internal', 'target_count': '2', 'groups_count': '1',
            'priority': 'Medium', 'source_type': 'Need', 'need': missing.pk,
            f'alloc_{missing.pk}': '2', 'unit_codes': json.dumps([self.org.code]),
        })

        self.assertFalse(
            TrainingPlanItem.objects.filter(plan=self.plan, title='بند ببيانات ناقصة').exists())

    def test_add_item_infers_program_from_linked_needs(self):
        self.client.force_login(self.planner)

        self.client.post(self.url(), {
            'action': 'add-item', 'title': 'بند يستنتج البرنامج',
            'delivery_type': 'Internal', 'target_count': '2', 'groups_count': '1',
            'priority': 'Medium', 'source_type': 'Need', 'need': self.need.pk,
            f'alloc_{self.need.pk}': '2', 'unit_codes': json.dumps([self.org.code]),
        })

        item = TrainingPlanItem.objects.get(plan=self.plan, title='بند يستنتج البرنامج')
        self.assertEqual(item.program_id, self.program.pk)

    def test_locked_plan_explains_state_and_keeps_pool_read_only(self):
        TrainingPlan.objects.filter(pk=self.plan.pk).update(status=Statuses.IN_PROGRESS)
        self.client.force_login(self.planner)

        response = self.client.get(self.url())

        self.assertContains(response, 'الخطة قيد التنفيذ')
        self.assertContains(response, 'بنود الخطة مقفلة بعد بدء التنفيذ')
        self.assertContains(response, 'class="pl-pool"')
        self.assertContains(response, 'data-pool-editable="0"')
        self.assertFalse(response.context['can_edit_items'])
        self.assertNotContains(response, 'data-modal-open="plan-item"')

    def test_reorder_items_persists_new_order(self):
        first = self.make_item('بند أ', 1)
        second = self.make_item('بند ب', 2)
        self.client.force_login(self.planner)

        response = self.client.post(self.url(), {
            'action': 'reorder-items', 'order': f'{second.pk},{first.pk}',
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'ok': True})
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.sort_order, 2)
        self.assertEqual(second.sort_order, 1)

    def test_reorder_rejects_partial_order(self):
        first = self.make_item('بند أ', 1)
        self.make_item('بند ب', 2)
        self.client.force_login(self.planner)

        response = self.client.post(self.url(), {
            'action': 'reorder-items', 'order': str(first.pk),
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['ok'])
        first.refresh_from_db()
        self.assertEqual(first.sort_order, 1)

    def test_reorder_blocked_after_submission(self):
        first = self.make_item('بند أ', 1)
        second = self.make_item('بند ب', 2)
        TrainingPlan.objects.filter(pk=self.plan.pk).update(status=Statuses.PENDING_APPROVAL)
        self.client.force_login(self.planner)

        response = self.client.post(self.url(), {
            'action': 'reorder-items', 'order': f'{second.pk},{first.pk}',
        }, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.json()['ok'])

    def test_unlink_rejects_removing_last_need_from_need_item(self):
        item = self.make_item('بند احتياج وحيد', 1)
        PlanItemNeed.objects.create(plan_item=item, need=self.need, allocated_count=4)
        self.client.force_login(self.planner)

        response = self.client.post(self.url(), {
            'action': 'unlink-need', 'item': item.pk, 'need': self.need.pk,
        })

        self.assertRedirects(response, self.url())
        self.assertTrue(
            PlanItemNeed.objects.filter(plan_item=item, need=self.need).exists())
        self.assertEqual(item.target_count, 4)

    def test_unlink_need_resyncs_units_and_jobs_from_remaining_links(self):
        item = self.make_item('بند باحتياجين', 1)
        other_org = OrgUnit.objects.create(code='COMPOSER-ORG-2', name='وحدة ثانية')
        other = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=other_org.code, org_unit_name=other_org.name,
            title='احتياج ثانٍ', status=Statuses.APPROVED, target_count=6,
            category=self.category, proposed_program=self.program,
        )
        job = JobTitle.objects.create(name='وظيفة الاحتياج الثاني')
        other.job_titles.add(job)
        PlanItemNeed.objects.create(plan_item=item, need=self.need, allocated_count=2)
        PlanItemNeed.objects.create(plan_item=item, need=other, allocated_count=3)
        item.units.set(OrgUnit.objects.filter(code__in=[self.org.code, other_org.code]))
        item.jobs.set([job])
        self.client.force_login(self.planner)

        response = self.client.post(self.url(), {
            'action': 'unlink-need', 'item': item.pk, 'need': self.need.pk,
        })

        self.assertRedirects(response, self.url())
        self.assertEqual(
            dict(item.need_links.values_list('need_id', 'allocated_count')),
            {other.pk: 3},
        )
        self.assertEqual(
            list(item.units.values_list('code', flat=True)), [other_org.code])
        self.assertEqual(list(item.jobs.values_list('pk', flat=True)), [job.pk])
        self.assertEqual(item.target_count, 3)

    def test_editable_items_expose_reorder_controls(self):
        self.make_item('بند أ', 1)
        self.make_item('بند ب', 2)
        self.client.force_login(self.planner)

        response = self.client.get(self.url())

        self.assertContains(response, 'data-item-move="up"')
        self.assertContains(response, 'data-item-move="down"')
        self.assertContains(response, 'class="pl-move"')
        self.assertContains(response, 'aria-label="تحريك البند لأعلى"')

    def test_central_initiative_item_rejects_need_drops(self):
        item = TrainingPlanItem.objects.create(
            plan=self.plan, title='مبادرة مركزية', source_type='CentralInitiative',
            initiative_reason='مبادرة مستقلة',
        )
        PlanItemInitiativeSettings.objects.create(
            plan_item=item, target_count=2, groups_count=1)
        self.client.force_login(self.planner)

        response = self.client.get(self.url())

        self.assertContains(response, 'data-item-source="CentralInitiative"')
        self.assertNotContains(response, 'pl-drop-hint')

    def test_locked_plan_hides_reorder_controls_and_shows_lock_state(self):
        self.make_item('بند مقفل', 1)
        TrainingPlan.objects.filter(pk=self.plan.pk).update(status=Statuses.IN_PROGRESS)
        self.client.force_login(self.planner)

        response = self.client.get(self.url())

        self.assertContains(response, 'وضع مقفل')
        self.assertNotContains(response, 'class="pl-move"')
        self.assertNotContains(response, 'data-modal-open="plan-item-edit"')

    def test_add_need_item_derives_title_from_need_when_blank(self):
        self.client.force_login(self.planner)

        response = self.client.post(self.url(), {
            'action': 'add-item', 'source_type': 'Need',
            'need': self.need.pk, f'alloc_{self.need.pk}': '3',
            'delivery_type': 'Internal', 'target_count': '3', 'groups_count': '1',
            'priority': 'Medium',
        })

        self.assertRedirects(response, self.url())
        item = TrainingPlanItem.objects.get(plan=self.plan)
        self.assertEqual(item.title, self.need.title)
        self.assertEqual(item.target_count, 3)

    def test_central_initiative_requires_explicit_title(self):
        self.client.force_login(self.planner)

        self.client.post(self.url(), {
            'action': 'add-item', 'source_type': 'CentralInitiative',
            'program': self.program.pk, 'initiative_reason': 'مبادرة بلا عنوان',
            'delivery_type': 'Internal', 'priority': 'Medium',
            'target_count': '4', 'groups_count': '1',
        })

        self.assertFalse(TrainingPlanItem.objects.filter(plan=self.plan).exists())

    def test_linked_need_jobs_are_forced_and_manual_choice_ignored(self):
        first_job = JobTitle.objects.create(name='وظيفة أولى للاحتياج')
        second_job = JobTitle.objects.create(name='وظيفة ثانية للاحتياج')
        extra_job = JobTitle.objects.create(name='وظيفة يدوية غير مرتبطة')
        self.need.job_titles.add(first_job, second_job)
        self.client.force_login(self.planner)

        page = self.client.get(self.url())
        card = next(card for card in page.context['need_pool'] if card['need'].pk == self.need.pk)
        self.assertEqual(set(card['job_ids'].split(',')), {str(first_job.pk), str(second_job.pk)})
        self.assertContains(page, f'data-need-jobs="{card["job_ids"]}"')
        self.assertContains(page, f'<option value="{first_job.pk}"')
        self.assertContains(page, f'<option value="{second_job.pk}"')

        response = self.client.post(self.url(), {
            'action': 'add-item', 'source_type': 'Need', 'title': 'بند وظائف مشتقة',
            'need': self.need.pk, f'alloc_{self.need.pk}': '2',
            'jobs': [extra_job.pk],
        })

        self.assertRedirects(response, self.url())
        item = TrainingPlanItem.objects.get(plan=self.plan)
        self.assertCountEqual(
            item.jobs.values_list('pk', flat=True), [first_job.pk, second_job.pk])

    def test_manual_jobs_allowed_when_linked_need_has_no_jobs(self):
        manual_job = JobTitle.objects.create(name='وظيفة يدوية مسموحة')
        self.client.force_login(self.planner)

        response = self.client.post(self.url(), {
            'action': 'add-item', 'source_type': 'Need', 'title': 'بند وظيفة يدوية',
            'need': self.need.pk, f'alloc_{self.need.pk}': '2',
            'jobs': [manual_job.pk],
        })

        self.assertRedirects(response, self.url())
        item = TrainingPlanItem.objects.get(plan=self.plan)
        self.assertCountEqual(item.jobs.values_list('pk', flat=True), [manual_job.pk])

    def test_inactive_manual_job_is_rejected(self):
        inactive_job = JobTitle.objects.create(name='وظيفة غير مفعلة', is_active=False)
        self.client.force_login(self.planner)

        self.client.post(self.url(), {
            'action': 'add-item', 'source_type': 'CentralInitiative', 'title': 'بند وظيفة مقفلة',
            'program': self.program.pk, 'initiative_reason': 'مبرر',
            'delivery_type': 'Internal', 'priority': 'Medium',
            'target_count': '2', 'groups_count': '1', 'jobs': [inactive_job.pk],
        })

        self.assertFalse(TrainingPlanItem.objects.filter(plan=self.plan).exists())

    def test_negative_estimated_cost_is_rejected(self):
        self.client.force_login(self.planner)

        self.client.post(self.url(), {
            'action': 'add-item', 'source_type': 'Need', 'title': 'بند تكلفة سالبة',
            'need': self.need.pk, f'alloc_{self.need.pk}': '2',
            'estimated_cost': '-5',
        })

        self.assertFalse(TrainingPlanItem.objects.filter(plan=self.plan).exists())

    def test_central_program_must_be_approved(self):
        draft_program = TrainingProgram.objects.create(
            name='برنامج غير معتمد', category=self.category, status=Statuses.DRAFT)
        self.client.force_login(self.planner)

        self.client.post(self.url(), {
            'action': 'add-item', 'source_type': 'CentralInitiative', 'title': 'بند برنامج مسودة',
            'program': draft_program.pk, 'initiative_reason': 'مبرر',
            'delivery_type': 'Internal', 'priority': 'Medium',
            'target_count': '2', 'groups_count': '1',
        })

        self.assertFalse(TrainingPlanItem.objects.filter(plan=self.plan).exists())

    def test_central_delivery_must_match_program(self):
        internal_program = TrainingProgram.objects.create(
            name='برنامج داخلي فقط', category=self.category, status=Statuses.APPROVED,
            allowed_delivery_type='Internal')
        self.client.force_login(self.planner)

        self.client.post(self.url(), {
            'action': 'add-item', 'source_type': 'CentralInitiative', 'title': 'بند تنفيذ خارجي',
            'program': internal_program.pk, 'initiative_reason': 'مبرر',
            'delivery_type': 'External', 'priority': 'Medium',
            'target_count': '2', 'groups_count': '1',
        })

        self.assertFalse(TrainingPlanItem.objects.filter(plan=self.plan).exists())

    def test_need_program_category_must_match_need_category(self):
        other_category = TrainingCategory.objects.create(name='تصنيف برنامج مختلف')
        other_program = TrainingProgram.objects.create(
            name='برنامج بتصنيف مختلف', category=other_category, status=Statuses.APPROVED)
        need = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.org.code, org_unit_name=self.org.name,
            title='احتياج بتصنيف غير متطابق', status=Statuses.APPROVED,
            category=self.category, proposed_program=other_program, target_count=4,
        )
        self.client.force_login(self.planner)

        self.client.post(self.url(), {
            'action': 'add-item', 'source_type': 'Need', 'title': 'بند تصنيف غير متطابق',
            'need': need.pk, f'alloc_{need.pk}': '2', 'program': other_program.pk,
        })

        self.assertFalse(TrainingPlanItem.objects.filter(plan=self.plan).exists())

    def test_item_forms_expose_autofill_and_lock_hooks(self):
        self.client.force_login(self.planner)

        response = self.client.get(self.url())

        self.assertContains(response, 'data-title-input')
        self.assertContains(response, 'data-title-hint')
        self.assertContains(response, 'data-jobs-lock-hint')
        script = (settings.BASE_DIR / 'static/js/app.js').read_text(encoding='utf-8')
        self.assertIn('ensureModalCancel', script)
        self.assertIn('data-modal-cancel', script)

    def test_edit_requires_item_identifier(self):
        self.client.force_login(self.planner)
        for item_id in ('', 'invalid'):
            with self.subTest(item_id=item_id):
                response = self.client.post(self.url(), {
                    'action': 'edit-item', 'item': item_id, 'source_type': 'Need',
                    'need': self.need.pk, f'alloc_{self.need.pk}': '2',
                })
                self.assertEqual(response.status_code, 302)
                self.assertFalse(self.plan.items.exists())

    def test_each_item_date_must_be_inside_plan_even_without_other_date(self):
        self.client.force_login(self.planner)
        for field in ('period_from', 'period_to'):
            for value in ('2025-12-31', '2027-01-01'):
                with self.subTest(field=field, value=value):
                    self.client.post(self.url(), {
                        'action': 'add-item', 'source_type': 'Need',
                        'need': self.need.pk, f'alloc_{self.need.pk}': '2', field: value,
                    })
                    self.assertFalse(self.plan.items.exists())

    def test_malformed_need_selection_is_not_silently_ignored(self):
        self.client.force_login(self.planner)
        self.client.post(self.url(), {
            'action': 'add-item', 'source_type': 'Need',
            'need': [self.need.pk, 'invalid'], f'alloc_{self.need.pk}': '2',
        })
        self.assertFalse(self.plan.items.exists())

    def test_central_units_require_array_and_active_units(self):
        inactive = OrgUnit.objects.create(code='INACTIVE-PLAN', name='وحدة مغلقة', is_active=False)
        self.client.force_login(self.planner)
        for extra in ({'unit_codes': '"COMPOSER-ORG"'},
                      {'unit_codes': '{"COMPOSER-ORG": true}'},
                      {'units': [inactive.pk]}):
            with self.subTest(extra=extra):
                self.client.post(self.url(), {
                    'action': 'add-item', 'source_type': 'CentralInitiative',
                    'title': 'مبادرة', 'program': self.program.pk, 'initiative_reason': 'مبرر',
                    'delivery_type': 'Internal', 'priority': 'Medium',
                    'target_count': '2', 'groups_count': '1', **extra,
                })
                self.assertFalse(self.plan.items.exists())

    def test_edit_preserves_custom_title_and_derives_jobs_then_allows_manual_jobs(self):
        inherited = JobTitle.objects.create(name='وظيفة موروثة')
        manual = JobTitle.objects.create(name='وظيفة بديلة')
        self.need.job_titles.add(inherited)
        item = self.make_item('اسم مخصص', 1)
        PlanItemNeed.objects.create(plan_item=item, need=self.need, allocated_count=2)
        self.client.force_login(self.planner)
        payload = {
            'action': 'edit-item', 'item': item.pk, 'source_type': 'Need',
            'title': 'اسم مخصص', 'need': self.need.pk,
            f'alloc_{self.need.pk}': '3', 'jobs': [manual.pk],
        }
        self.client.post(self.url(), payload)
        item.refresh_from_db()
        self.assertEqual(item.title, 'اسم مخصص')
        self.assertCountEqual(item.jobs.values_list('pk', flat=True), [inherited.pk])
        self.need.job_titles.clear()
        payload['title'] = '   '
        self.client.post(self.url(), payload)
        item.refresh_from_db()
        self.assertEqual(item.title, self.need.title)
        self.assertCountEqual(item.jobs.values_list('pk', flat=True), [manual.pk])



class PlanEventIntegrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(
            name='برنامج تكامل الخطة', status=Statuses.APPROVED)
        cls.center = TrainingCenter.objects.create(name='مركز تنفيذ الاحتياج')
        cls.hall = Hall.objects.create(center=cls.center, name='قاعة تنفيذ الاحتياج', capacity=50)
        cls.plan = TrainingPlan.objects.create(
            name='خطة تكامل الأحداث', year=2026,
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31), status=Statuses.APPROVED)
        cls.item = TrainingPlanItem.objects.create(
            plan=cls.plan, program=cls.program, title='بند تكامل الأحداث',
            source_type='CentralInitiative',
            period_from=date(2026, 3, 1), period_to=date(2026, 3, 31))
        PlanItemInitiativeSettings.objects.create(
            plan_item=cls.item, target_count=10, groups_count=20)
        cls.manager = make_user('plan_event_manager', make_role('PlanEventManager', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_PLANS, Caps.TRAINING_EVENTS,
        ]))
        cls.approver = make_user('plan_event_approver', make_role('PlanEventApprover', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_APPROVE,
        ]))

    def make_event(self, name, target_count=1, start='2026-03-05', end='2026-03-06',
                   status=Statuses.APPROVED):
        return TrainingEvent.objects.create(
            program=self.program, plan_item=self.item, source='Plan', name=name,
            target_count=target_count, start_date=start, end_date=end, status=status)

    def make_group(self, event, capacity=1, status=Statuses.PLANNED):
        return EventGroup.objects.create(
            event=event, name=f'مجموعة {event.pk}-{status}', capacity=capacity,
            start_date=event.start_date, end_date=event.end_date, status=status)

    def event_payload(self, **changes):
        return {
            'source': 'Plan', 'plan_item': self.item.pk,
            'delivery_type': 'Internal', 'delivery_mode': 'InPerson',
            'start_date': '2026-03-10', 'end_date': '2026-03-12',
            'target_count': '4', **changes,
        }

    def test_planned_event_uses_existing_approval_and_can_return_to_draft(self):
        event = self.make_event('جاهزية', status=Statuses.DRAFT)
        group = self.make_group(event)
        group.center, group.hall = self.center, self.hall
        group.save()
        EventDay.objects.create(group=group, date='2026-03-05')
        unit = EventTargetUnit.objects.create(event=event, org_unit_code='A', required_count=1)
        GroupTargetAllocation.objects.create(group=group, target_unit=unit, allocated_count=1)
        self.client.force_login(self.manager)
        url = reverse('training:event_detail', args=[event.pk])
        self.assertContains(self.client.get(url), 'تأكيد الجاهزية')
        self.client.post(url, {'action': 'submit'})
        event.refresh_from_db()
        self.assertEqual(event.status, Statuses.APPROVED)
        self.client.post(url, {'action': 'undo', 'reason': 'تصحيح'})
        event.refresh_from_db()
        self.assertEqual(event.status, Statuses.DRAFT)
        event.source, event.plan_item = 'Exceptional', None
        event.save()
        self.client.post(url, {'action': 'submit'})
        event.refresh_from_db()
        self.assertEqual(event.status, Statuses.PENDING_APPROVAL)

    def test_event_create_derives_program_and_blank_name_from_plan(self):
        self.client.force_login(self.manager)
        response = self.client.post(reverse('training:event_create'), self.event_payload(
            exceptional_reason='قيمة قديمة', online_link='https://example.com/old'))
        self.assertEqual(response.status_code, 302)
        event = TrainingEvent.objects.get(plan_item=self.item)
        self.assertEqual(event.program, self.program)
        self.assertEqual(event.name, self.item.title)
        self.assertEqual(event.exceptional_reason, '')
        self.assertEqual(event.online_link, '')

    def test_event_form_metadata_uses_remaining_and_restores_current_allocation(self):
        event = self.make_event('الحدث الجاري', target_count=4, status=Statuses.DRAFT)
        self.make_event('حدث آخر', target_count=3)
        self.make_event('حدث ملغى', target_count=8, status=Statuses.CANCELLED)
        self.client.force_login(self.manager)
        create = self.client.get(reverse('training:event_create') + '?modal=1')
        form = create.context['form']
        self.assertEqual(list(form.fields)[:4], ['source', 'plan_item', 'program', 'name'])
        metadata = json.loads(form.fields['source'].widget.attrs['data-event-plans'])
        self.assertEqual(metadata[str(self.item.pk)]['remaining'], 3)
        self.assertContains(create, 'data-remote-form')
        self.assertContains(create, 'data-event-plans')
        self.assertContains(create, 'data-modal-close')
        edit = self.client.get(reverse('training:event_edit', args=[event.pk]) + '?modal=1')
        metadata = json.loads(edit.context['form'].fields['source'].widget.attrs['data-event-plans'])
        self.assertEqual(metadata[str(self.item.pk)]['remaining'], 7)
        self.assertContains(edit, 'data-remote-form')

    def test_event_rejects_overallocation_and_zero_even_without_program_posted(self):
        self.make_event('مخصص', target_count=8)
        self.client.force_login(self.manager)
        for count in ('0', '3'):
            with self.subTest(count=count):
                response = self.client.post(reverse('training:event_create'), self.event_payload(target_count=count))
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context['form'].errors)
                self.assertEqual(TrainingEvent.objects.count(), 1)

    def test_event_edit_preserves_custom_name_and_own_allocation(self):
        event = self.make_event('اسم مخصص', target_count=8, status=Statuses.DRAFT)
        self.make_event('باقي العدد', target_count=2)
        self.client.force_login(self.manager)
        response = self.client.post(reverse('training:event_edit', args=[event.pk]),
                                    self.event_payload(target_count='8', name='اسم مخصص'))
        self.assertEqual(response.status_code, 302)
        event.refresh_from_db()
        self.assertEqual(event.name, 'اسم مخصص')
        self.assertEqual(event.target_count, 8)

    def test_exceptional_event_requires_program_name_and_reason(self):
        self.client.force_login(self.manager)
        response = self.client.post(reverse('training:event_create'), self.event_payload(
            source='Exceptional', plan_item='', exceptional_reason='   '))
        self.assertEqual(response.status_code, 200)
        self.assertTrue({'name', 'program', 'exceptional_reason'} <= set(response.context['form'].errors))

    def test_online_event_requires_link_and_clears_it_when_in_person(self):
        self.client.force_login(self.manager)
        response = self.client.post(reverse('training:event_create'), self.event_payload(
            source='Exceptional', plan_item='', name='حدث أونلاين',
            program=self.program.pk, exceptional_reason='مبرر',
            delivery_mode='Online', online_link=''))
        self.assertEqual(response.status_code, 200)
        self.assertIn('online_link', response.context['form'].errors)
        self.assertFalse(TrainingEvent.objects.filter(name='حدث أونلاين').exists())

    def test_event_edit_link_and_row_action_open_in_modal(self):
        event = self.make_event('مسودة قابلة للتعديل', status=Statuses.DRAFT)
        self.client.force_login(self.manager)
        edit_url = reverse('training:event_edit', args=[event.pk])
        detail = self.client.get(reverse('training:event_detail', args=[event.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, f'href="{edit_url}" data-form-modal')
        listing = self.client.get(reverse('training:events'))
        row = next(r for r in listing.context['table_rows'] if r['obj'].pk == event.pk)
        edit_action = next(a for a in row['actions'] if a['label'] == 'تعديل')
        self.assertTrue(edit_action['modal'])

    def test_event_workspace_uses_standard_header_and_links_stages_to_tabs(self):
        event = self.make_event('حدث واجهة', status=Statuses.OPEN_NOMINATION)
        self.client.force_login(self.manager)
        response = self.client.get(reverse('training:event_detail', args=[event.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class="page-head"')
        self.assertContains(response, f'href="{reverse("training:events")}"')
        self.assertNotContains(response, 'ew-head')
        for tab in ('groups', 'nominations', 'operations', 'results'):
            self.assertContains(response, f'href="?tab={tab}"')
        self.assertEqual(response.content.count(b'aria-current="step"'), 1)

    def test_event_workflow_actions_are_available_from_every_tab(self):
        event = self.make_event('حدث قيد الاعتماد', status=Statuses.PENDING_APPROVAL)
        self.client.force_login(self.approver)
        response = self.client.get(reverse('training:event_detail', args=[event.pk]))
        self.assertContains(response, 'data-modal-open="event-return"')
        self.assertContains(response, 'data-modal="event-return"')

    def test_event_tables_expose_local_filtering_and_grouped_toolbar(self):
        event = self.make_event('حدث جداول', status=Statuses.DRAFT)
        self.client.force_login(self.manager)
        response = self.client.get(reverse('training:event_detail', args=[event.pk]),
                                   {'tab': 'groups'})
        self.assertContains(response, 'data-dt-local')
        self.assertContains(response, 'data-dt-clear')
        self.assertContains(response, 'class="toolbar-actions"')

    def test_every_workspace_tab_renders_with_shared_modals(self):
        from .views.events import EVENT_TABS
        event = self.make_event('حدث كل التبويبات', status=Statuses.APPROVED)
        self.client.force_login(self.manager)
        url = reverse('training:event_detail', args=[event.pk])
        for tab in sorted(EVENT_TABS):
            with self.subTest(tab=tab):
                response = self.client.get(url, {'tab': tab})
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'class="page-head"')
                self.assertContains(response, 'class="event-modals"')
                self.assertContains(response, 'data-modal="request-change"')

    def test_workspace_tab_export_supports_pdf_xlsx_and_csv(self):
        event = self.make_event('حدث تصدير', status=Statuses.APPROVED)
        self.make_group(event)
        self.client.force_login(self.manager)
        url = reverse('training:event_detail', args=[event.pk])
        pdf = self.client.get(url, {'tab': 'groups', 'export': 'pdf'})
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf['Content-Type'], 'application/pdf')
        xlsx = self.client.get(url, {'tab': 'groups', 'export': 'xlsx'})
        self.assertEqual(xlsx.status_code, 200)
        self.assertIn('spreadsheetml', xlsx['Content-Type'])
        csv = self.client.get(url, {'tab': 'groups', 'export': 'csv'})
        self.assertEqual(csv.status_code, 200)
        self.assertIn('csv', csv['Content-Type'])
        self.assertIn('المجموعات'.encode('utf-8'), csv.content)
        table_pdf = self.client.get(url, {'tab': 'groups', 'table': 'groups', 'export': 'pdf'})
        self.assertEqual(table_pdf.status_code, 200)
        self.assertEqual(table_pdf['Content-Type'], 'application/pdf')

    def test_allocation_usage_excludes_cancelled_events_and_groups(self):
        active = self.make_event('حدث نشط', target_count=3)
        self.make_group(active)
        self.make_group(active, status=Statuses.CANCELLED)
        cancelled = self.make_event('حدث ملغي', target_count=7, status=Statuses.CANCELLED)
        self.make_group(cancelled)
        self.assertEqual(self.item.allocation_usage(), (3, 1))

    def test_event_target_increase_cannot_exceed_item_total(self):
        current = self.make_event('الحدث الحالي', target_count=3)
        self.make_event('حدث آخر', target_count=4, start='2026-03-10', end='2026-03-11')
        self.assertIsNone(self.item.validate_event_allocation(
            6, date(2026, 3, 5), date(2026, 3, 6), 'Internal', self.program,
            existing=current))
        self.assertIn('الحد الأقصى لهذا الحدث 6', self.item.validate_event_allocation(
            7, date(2026, 3, 5), date(2026, 3, 6), 'Internal', self.program,
            existing=current))

    def test_group_quota_rejects_new_group_when_full(self):
        self.item.source_type = 'CentralInitiative'
        self.item.save(update_fields=['source_type'])
        settings = self.item.initiative_settings
        settings.groups_count = 2
        settings.save(update_fields=['groups_count', 'updated_at'])
        active = self.make_event('حدث بمجموعتين')
        self.make_group(active)
        self.make_group(active)
        cancelled = self.make_event('حدث ملغي', status=Statuses.CANCELLED)
        self.make_group(cancelled)
        error = self.item.validate_event_allocation(
            1, date(2026, 3, 12), date(2026, 3, 13), 'Internal', self.program)
        self.assertIn('لا توجد مجموعات متبقية', error)

    def test_plan_event_modal_previews_remaining_and_saves_selected_count_only(self):
        self.make_event('حدث موجود', target_count=4)
        self.client.force_login(self.manager)
        plan_url = reverse('training:plan_detail', args=[self.plan.pk])
        self.assertContains(self.client.get(plan_url), 'متاح 6')
        url = reverse('training:event_create') + f'?modal=1&plan_item={self.item.pk}'
        response = self.client.get(url)
        form = response.context['form']
        self.assertEqual(form.initial['target_count'], 6)
        self.assertEqual(form.initial['name'], self.item.title)
        self.assertEqual(form.initial['start_date'], '2026-03-01')
        self.assertEqual(self.item.allocation_usage()[0], 4)
        response = self.client.post(url, self.event_payload(target_count=3))
        self.assertTrue(response.json()['ok'])
        self.assertEqual(self.item.allocation_usage()[0], 7)
        self.assertContains(self.client.get(plan_url), 'متاح 3')
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.status, Statuses.IN_PROGRESS)

    def test_event_target_must_cover_all_active_groups_and_source_is_preserved(self):
        event = self.make_event('حدث بمجموعات', target_count=8, status=Statuses.DRAFT)
        self.make_group(event, capacity=3)
        self.make_group(event, capacity=4)
        self.make_group(event, capacity=2, status=Statuses.CANCELLED)
        self.client.force_login(self.manager)
        url = reverse('training:event_edit', args=[event.pk])
        data = self.event_payload(start_date=event.start_date, end_date=event.end_date, target_count=5)
        self.assertContains(self.client.post(url, data), 'إجمالي سعة المجموعات')
        data['target_count'] = 7
        self.assertEqual(self.client.post(url, data).status_code, 302)
        data.update(source='Exceptional', program=self.program.pk, name='استثنائي', exceptional_reason='مبرر')
        self.assertContains(self.client.post(url, data), 'لا يمكن تغيير مصدر الحدث')
        event.refresh_from_db()
        self.assertEqual(event.plan_item_id, self.item.pk)

    def test_change_request_revalidates_allocation_before_approval(self):
        event = self.make_event('حدث قيد التعديل', target_count=3)
        change = EventChangeRequest.objects.create(
            event=event, reason='زيادة المستهدف', status=Statuses.PENDING_APPROVAL,
            start_date=event.start_date, end_date=event.end_date, target_count=7)
        self.make_event('حدث آخر', target_count=4, start='2026-03-10', end='2026-03-11')
        self.client.force_login(self.approver)
        response = self.client.post(
            reverse('training:event_detail', args=[event.pk]),
            {'action': 'approve-change', 'change': change.pk})
        self.assertEqual(response.status_code, 302)
        event.refresh_from_db()
        change.refresh_from_db()
        self.assertEqual(event.target_count, 3)
        self.assertEqual(change.status, Statuses.PENDING_APPROVAL)

    def make_linked_need(self):
        org = OrgUnit.objects.create(code='EXEC-NEED-ORG', name='وحدة تنفيذ الاحتياج')
        cycle = NeedsSurveyCycle.objects.create(
            name='حصر تنفيذ الاحتياج', target_year=2026, status=Statuses.OPEN,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        request = NeedsSurveyRequest.objects.create(cycle=cycle)
        NeedsSurveyUnit.objects.create(
            cycle=cycle, request=request, org_unit_code=org.code, org_unit_name=org.name)
        need = TrainingNeed.objects.create(
            cycle=cycle, org_unit_code=org.code, org_unit_name=org.name,
            title='احتياج دورة التنفيذ', status=Statuses.APPROVED,
            proposed_program=self.program, target_count=10, approved_count=10,
        )
        PlanItemNeed.objects.create(plan_item=self.item, need=need, allocated_count=10)
        need.sync_execution_status()
        return need

    def test_group_tracks_only_its_unit_jobs_and_completed_quota(self):
        from training.models import JobTitle
        first = self.make_linked_need()
        self.item.source_type = 'Need'
        self.item.save(update_fields=['source_type'])
        other = TrainingNeed.objects.create(
            cycle=first.cycle, org_unit_code='OTHER', org_unit_name='وحدة أخرى',
            title='احتياج آخر', proposed_program=self.program, status=Statuses.NEED_CONVERTED,
            target_count=4, approved_count=4)
        PlanItemNeed.objects.create(plan_item=self.item, need=other, allocated_count=4)
        job = JobTitle.objects.create(name='وظيفة الوحدة الأولى')
        other_job = JobTitle.objects.create(name='وظيفة الوحدة الثانية')
        first.job_titles.add(job)
        other.job_titles.add(other_job)
        self.item.jobs.set([job, other_job])
        event = self.make_event('تنفيذ جزئي', target_count=14)
        self.client.force_login(self.manager)
        self.client.post(reverse('training:event_detail', args=[event.pk]), {
            'action': 'add-group', 'name': 'مجموعة أولى', 'unit_count_' + first.org_unit_code: 6,
            'start_date': '2026-03-05', 'end_date': '2026-03-06',
            'center': self.center.pk, 'hall': self.hall.pk,
        })
        target = event.target_units.get()
        self.assertEqual(list(target.jobs.all()), [job])
        event.groups.update(status=Statuses.COMPLETED)
        TrainingNeed.sync_execution_statuses([first.pk, other.pk])
        first.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(first.status, Statuses.NEED_PLANNED_EXECUTION)
        self.assertEqual(other.status, Statuses.NEED_CONVERTED)
        group = self.make_group(event, capacity=4, status=Statuses.COMPLETED)
        GroupTargetAllocation.objects.create(group=group, target_unit=target, allocated_count=4)
        TrainingNeed.sync_execution_statuses([first.pk, other.pk])
        first.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(first.status, Statuses.NEED_EXECUTED)
        self.assertEqual(other.status, Statuses.NEED_CONVERTED)

    def test_need_status_tracks_plan_event_execution_and_reopening(self):
        need = self.make_linked_need()
        self.assertEqual(need.status, Statuses.NEED_CONVERTED)
        event = self.make_event('حدث تنفيذ الاحتياج', target_count=10)
        need.sync_execution_status()
        self.assertEqual(need.status, Statuses.NEED_CONVERTED)

        self.client.force_login(self.manager)
        response = self.client.post(reverse('training:event_detail', args=[event.pk]), {
            'action': 'add-group', 'name': 'مجموعة تنفيذ الاحتياج',
            'unit_count_' + need.org_unit_code: 10,
            'start_date': '2026-03-05', 'end_date': '2026-03-06', 'capacity': 10,
            'center': self.center.pk, 'hall': self.hall.pk,
        })
        self.assertEqual(response.status_code, 302)
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_PLANNED_EXECUTION)

        TrainingEvent.objects.filter(pk=event.pk).update(status=Statuses.PENDING_RESULTS)
        self.client.force_login(self.approver)
        self.client.post(reverse('training:event_detail', args=[event.pk]), {
            'action': 'approve-results',
        })
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_EXECUTED)

        self.client.post(reverse('training:event_detail', args=[event.pk]), {'action': 'close'})
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_EXECUTED)
        self.client.post(reverse('training:event_detail', args=[event.pk]), {
            'action': 'reopen', 'reason': 'مراجعة النتائج',
        })
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_PLANNED_EXECUTION)

        self.client.force_login(self.manager)
        self.client.post(reverse('training:event_detail', args=[event.pk]), {
            'action': 'cancel', 'reason': 'إلغاء الحدث',
        })
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_CONVERTED)

    def test_deleting_event_group_restores_plan_linked_status(self):
        need = self.make_linked_need()
        event = self.make_event('حدث حذف المجموعة')
        group = self.make_group(event, capacity=10)
        need.sync_execution_status()
        self.assertEqual(need.status, Statuses.NEED_PLANNED_EXECUTION)
        self.client.force_login(self.manager)
        response = self.client.post(
            reverse('training:event_item_delete', args=[event.pk, 'group', group.pk]))
        self.assertEqual(response.status_code, 302)
        need.refresh_from_db()
        self.assertEqual(need.status, Statuses.NEED_CONVERTED)

    def test_only_cancelling_last_active_event_restores_plan_to_approved(self):
        first = self.make_event('أول')
        second = self.make_event('ثان')
        for event, expected in [(None, Statuses.IN_PROGRESS), (first, Statuses.IN_PROGRESS),
                                (second, Statuses.APPROVED)]:
            if event:
                TrainingEvent.objects.filter(pk=event.pk).update(status=Statuses.CANCELLED)
            TrainingPlanItem.refresh_many([self.item], persist=True)
            self.plan.refresh_from_db()
            self.assertEqual(self.plan.status, expected)

    def test_metrics_are_distinct_and_include_cancelled_event_costs(self):
        settings = self.item.initiative_settings
        settings.target_count = 2
        settings.save(update_fields=['target_count', 'updated_at'])
        first = self.make_event('النتائج الأولى', start='2026-03-05', end='2026-03-06')
        second = self.make_event('النتائج الثانية', start='2026-03-10', end='2026-03-11')
        cancelled = self.make_event(
            'النتائج الملغاة', start='2026-03-15', end='2026-03-16', status=Statuses.CANCELLED)
        first_group = self.make_group(first)
        second_group = self.make_group(second)
        cancelled_group = self.make_group(cancelled)
        TrainingResult.objects.create(
            event=first, group=first_group, employee_file_number='1',
            status='Passed', approved=True)
        TrainingResult.objects.create(
            event=second, group=second_group, employee_file_number='1',
            status='Failed', approved=True)
        TrainingResult.objects.create(
            event=first, group=first_group, employee_file_number='2',
            status='Failed', approved=True)
        TrainingResult.objects.create(
            event=second, group=second_group, employee_file_number='3',
            status='Passed', approved=False)
        TrainingResult.objects.create(
            event=cancelled, group=cancelled_group, employee_file_number='4',
            status='Passed', approved=True)
        inactive_group = self.make_group(first, status=Statuses.CANCELLED)
        TrainingResult.objects.create(event=first, group=inactive_group, employee_file_number='5',
                                      status='Passed', approved=True)
        EventCost.objects.create(event=first, cost_item='Misc', actual_cost=100)
        EventCost.objects.create(event=cancelled, cost_item='Misc', actual_cost=40)

        TrainingPlanItem.refresh_many([self.item], persist=True)
        self.item.refresh_from_db()
        self.plan.refresh_from_db()
        self.assertEqual(self.item.completed_count, 2)
        self.assertEqual(self.item.passed_count, 1)
        self.assertEqual(self.item.actual_cost, 140)
        self.assertEqual(self.item.status, Statuses.COMPLETED)
        self.assertEqual(self.plan.status, Statuses.IN_PROGRESS)


class EventApprovalWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(name='برنامج معتمد', status=Statuses.APPROVED)
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='حدث للاعتماد', status=Statuses.PENDING_APPROVAL,
            start_date='2026-01-01', end_date='2026-01-02',
        )
        cls.officer = make_user(
            'officer', make_role('EventOfficer', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_EVENTS]),
        )
        cls.approver = make_user(
            'approver', make_role('Approver', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_APPROVE]),
        )
        cls.assessor = make_user(
            'assessor', make_role(
                'Assessor', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_ASSESSMENT]),
        )

    def url(self):
        return reverse('training:event_detail', args=[self.event.pk])

    def test_approver_returns_event_with_reason(self):
        from core.services import notify
        from core.models import Notification
        pending = notify(self.approver, 'Review event', category='Action',
                         subject_type='TrainingEvent', subject_id=self.event.pk)
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'return', 'reason': 'البيانات ناقصة'})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.RETURNED)
        pending.refresh_from_db()
        self.assertIsNotNone(pending.completed_at)
        self.assertTrue(Notification.objects.filter(user=self.officer, subject_type='TrainingEvent',
                        subject_id=str(self.event.pk), category='Action', completed_at__isnull=True).exists())

    def test_event_return_requires_reason(self):
        from core.services import notify
        pending = notify(self.approver, 'Review event', category='Action',
                         subject_type='TrainingEvent', subject_id=self.event.pk)
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'return'})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.PENDING_APPROVAL)
        pending.refresh_from_db()
        self.assertIsNone(pending.completed_at)

    def test_event_officer_cannot_return_event(self):
        self.client.force_login(self.officer)
        self.client.post(self.url(), {'action': 'return', 'reason': 'غير مصرح'})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.PENDING_APPROVAL)

    def test_results_can_be_returned_for_correction(self):
        TrainingEvent.objects.filter(pk=self.event.pk).update(status=Statuses.PENDING_RESULTS)
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'return-results', 'reason': 'درجة غير صحيحة'})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.IN_PROGRESS)

    def test_results_submission_requires_a_result_for_each_confirmed_nomination(self):
        self.event.status = Statuses.IN_PROGRESS
        self.event.save(update_fields=['status'])
        group = EventGroup.objects.create(
            event=self.event, name='مجموعة النتائج', start_date='2026-01-01',
            end_date='2026-01-02', status=Statuses.IN_PROGRESS)
        Nomination.objects.create(
            event=self.event, group=group, employee_file_number='RESULT-1',
            employee_name='متدرب', status='Confirmed')
        self.client.force_login(self.assessor)

        response = self.client.post(self.url(), {'action': 'submit-results'}, follow=True)

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.IN_PROGRESS)
        self.assertContains(response, 'احتسب نتائج جميع المرشحين المؤكدين أولًا')

    def test_pending_review_result_cannot_be_approved(self):
        TrainingEvent.objects.filter(pk=self.event.pk).update(status=Statuses.PENDING_RESULTS)
        group = EventGroup.objects.create(
            event=self.event, name='مجموعة النتائج', start_date='2026-01-01',
            end_date='2026-01-02', status=Statuses.IN_PROGRESS)
        Nomination.objects.create(
            event=self.event, group=group, employee_file_number='RESULT-2',
            employee_name='متدرب', status='Confirmed')
        result = TrainingResult.objects.create(
            event=self.event, group=group, employee_file_number='RESULT-2',
            employee_name='متدرب', status='PendingReview')
        self.client.force_login(self.approver)

        response = self.client.post(self.url(), {'action': 'approve-results'}, follow=True)

        self.event.refresh_from_db()
        result.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.PENDING_RESULTS)
        self.assertFalse(result.approved)
        self.assertContains(response, 'قيد المراجعة')

    def test_global_results_approval_checks_missing_confirmed_results(self):
        TrainingEvent.objects.filter(pk=self.event.pk).update(status=Statuses.PENDING_RESULTS)
        group = EventGroup.objects.create(
            event=self.event, name='مجموعة النتائج', start_date='2026-01-01',
            end_date='2026-01-02', status=Statuses.IN_PROGRESS)
        for file_number in ('RESULT-4', 'RESULT-5'):
            Nomination.objects.create(
                event=self.event, group=group, employee_file_number=file_number,
                employee_name='متدرب', status='Confirmed')
        result = TrainingResult.objects.create(
            event=self.event, group=group, employee_file_number='RESULT-4',
            employee_name='متدرب', status='Passed')
        self.client.force_login(self.approver)

        response = self.client.post(
            reverse('training:results_approve'), {'event': self.event.pk}, follow=True)

        result.refresh_from_db()
        self.assertFalse(result.approved)
        self.assertContains(response, 'المتبقي 1')

    def test_approving_results_keeps_cancelled_group_and_its_result_unchanged(self):
        TrainingEvent.objects.filter(pk=self.event.pk).update(status=Statuses.PENDING_RESULTS)
        active_group = EventGroup.objects.create(
            event=self.event, name='مجموعة مكتملة', start_date='2026-01-01',
            end_date='2026-01-02', status=Statuses.IN_PROGRESS)
        cancelled_group = EventGroup.objects.create(
            event=self.event, name='مجموعة ملغاة', start_date='2026-01-01',
            end_date='2026-01-02', status=Statuses.CANCELLED)
        active_nomination = Nomination.objects.create(
            event=self.event, group=active_group, employee_file_number='RESULT-6',
            employee_name='متدرب', status='Confirmed')
        cancelled_nomination = Nomination.objects.create(
            event=self.event, group=cancelled_group, employee_file_number='RESULT-7',
            employee_name='متدرب آخر', status='Confirmed')
        active_result = TrainingResult.objects.create(
            event=self.event, group=active_group, nomination=active_nomination,
            employee_file_number='RESULT-6', employee_name='متدرب', status='Passed')
        cancelled_result = TrainingResult.objects.create(
            event=self.event, group=cancelled_group, nomination=cancelled_nomination,
            employee_file_number='RESULT-7', employee_name='متدرب آخر', status='Passed')
        self.client.force_login(self.approver)

        self.client.post(self.url(), {'action': 'approve-results'})

        self.event.refresh_from_db()
        active_group.refresh_from_db()
        cancelled_group.refresh_from_db()
        active_result.refresh_from_db()
        cancelled_result.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.COMPLETED)
        self.assertEqual(active_group.status, Statuses.COMPLETED)
        self.assertEqual(cancelled_group.status, Statuses.CANCELLED)
        self.assertTrue(active_result.approved)
        self.assertFalse(cancelled_result.approved)
        self.assertFalse(self.event.certificates.exists())
        self.assertEqual(active_result.sap_logs.get().payload['certificate'], '')
        manager = make_user('issuer', make_role('Issuer', [
            Caps.TRAINING_VIEW, Caps.TRAINING_APPROVE, Caps.TRAINING_EVENTS]))
        self.client.force_login(manager)
        TrainingProgram.objects.filter(pk=self.program.pk).update(suggested_days=6, suggested_hours=30)
        day = EventDay.objects.create(group=active_group, date='2026-01-01')
        EventSession.objects.create(day=day, title='جلسة', start_time='09:00', end_time='12:00',
                                    execution_status='Executed')
        issue_url = reverse('training:certificate_issue', args=[active_group.pk])
        self.assertContains(self.client.get(issue_url), 'مدة الدورة على الشهادة 30 ساعة')
        self.client.post(issue_url)
        self.client.post(issue_url)
        certificate = self.event.certificates.get()
        self.assertEqual(certificate.result_id, active_result.pk)
        self.assertEqual(certificate.hours, 30)
        self.assertEqual(active_result.sap_logs.get().payload['certificate'], 'Pass')
        self.client.post(reverse('training:certificate_revoke', args=[certificate.pk]),
                         {'reason': 'تصحيح'})
        self.assertEqual(active_result.sap_logs.get().payload['certificate'], '')

        old_code = certificate.code
        self.client.post(issue_url)
        certificate.refresh_from_db()
        self.assertTrue(certificate.revoked)
        self.client.post(f'{issue_url}?reissue={certificate.pk}', {'reason': 'تصحيح البيانات'})
        certificate.refresh_from_db()
        self.assertFalse(certificate.revoked)
        self.assertNotEqual(certificate.code, old_code)
        self.assertEqual(certificate.hours, 30)

    def test_certificate_hours_fall_back_to_all_days_without_inventing_an_hour(self):
        from training.views.operations import certificate_hours
        self.program.suggested_hours = 0
        self.event.program = self.program
        group = EventGroup.objects.create(event=self.event, name='مجموعة', start_date='2026-01-01',
                                          end_date='2026-01-02')
        self.assertEqual(certificate_hours(group), 0)
        for date in ('2026-01-01', '2026-01-02'):
            day = EventDay.objects.create(group=group, date=date)
            EventSession.objects.create(day=day, title='جلسة', start_time='09:00', end_time='11:15',
                                        execution_status='Executed')
        self.assertEqual(certificate_hours(group), Decimal('4.50'))

    def test_results_approval_requires_one_in_scope_event(self):
        self.event.status = Statuses.PENDING_RESULTS
        self.event.save()
        group = EventGroup.objects.create(event=self.event, name='A', start_date='2026-01-01',
                                          end_date='2026-01-02')
        result = TrainingResult.objects.create(event=self.event, group=group, status='Passed',
                                               employee_file_number='T1', employee_name='T')
        url = reverse('training:results_approve')
        self.client.force_login(self.approver)
        self.client.post(url, {})
        result.refresh_from_db()
        self.assertFalse(result.approved)
        local = make_user('local-approval', make_role('LocalApproval', [
            Caps.TRAINING_VIEW, Caps.TRAINING_APPROVE], scope=Role.SCOPE_ORG))
        self.client.force_login(local)
        self.assertEqual(self.client.post(url, {'event': self.event.pk}).status_code, 404)
        result.refresh_from_db()
        self.assertFalse(result.approved)

    def test_cancelling_event_cancels_groups_and_active_nominations(self):
        self.event.status = Statuses.APPROVED
        self.event.save(update_fields=['status'])
        group = EventGroup.objects.create(
            event=self.event, name='مجموعة الإلغاء', start_date='2026-01-01',
            end_date='2026-01-02')
        nomination = Nomination.objects.create(
            event=self.event, group=group, employee_file_number='RESULT-3',
            employee_name='متدرب', status='Confirmed')
        self.client.force_login(self.officer)

        self.client.post(self.url(), {'action': 'cancel', 'reason': 'تعذر التنفيذ'})

        self.event.refresh_from_db()
        group.refresh_from_db()
        nomination.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.CANCELLED)
        self.assertEqual(group.status, Statuses.CANCELLED)
        self.assertEqual(nomination.status, 'Cancelled')


class RewardStatementWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.statement = RewardStatement.objects.create(
            category='Trainer', year=2026, month=3, status=Statuses.PENDING_APPROVAL,
        )
        cls.approver = make_user(
            'approver', make_role('Approver', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_APPROVE]),
        )
        cls.cost_officer = make_user(
            'cost', make_role('CostOfficer', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_REWARDS]),
        )

    def url(self):
        return reverse('training:reward_statement_detail', args=[self.statement.pk])

    def test_approver_returns_statement_to_draft(self):
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'return', 'reason': 'ساعات غير دقيقة'})
        self.statement.refresh_from_db()
        self.assertEqual(self.statement.status, Statuses.DRAFT)
        self.assertEqual(self.statement.return_reason, 'ساعات غير دقيقة')

    def test_return_requires_reason(self):
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'return'})
        self.statement.refresh_from_db()
        self.assertEqual(self.statement.status, Statuses.PENDING_APPROVAL)

    def test_cost_officer_cannot_return_statement(self):
        self.client.force_login(self.cost_officer)
        response = self.client.post(self.url(), {'action': 'return', 'reason': 'غير مصرح'})
        self.assertEqual(response.status_code, 403)
        self.statement.refresh_from_db()
        self.assertEqual(self.statement.status, Statuses.PENDING_APPROVAL)


class RewardCalculationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        from training.models import Trainer, Coordinator, GroupTrainer, GroupCoordinator, RewardSetting
        cls.program = TrainingProgram.objects.create(name='برنامج المكافآت')
        cls.event = TrainingEvent.objects.create(program=cls.program, name='حدث المكافآت',
            start_date='2026-01-01', end_date='2026-02-05', status=Statuses.COMPLETED)
        cls.group = EventGroup.objects.create(event=cls.event, name='مجموعة عابرة للشهور',
            start_date='2026-01-01', end_date='2026-02-05', status=Statuses.COMPLETED)
        cls.trainer = Trainer.objects.create(file_number='REWARD-T', full_name='مدرب مكافآت')
        cls.coordinator = Coordinator.objects.create(file_number='REWARD-C', full_name='منسق مكافآت')
        GroupTrainer.objects.create(group=cls.group, trainer=cls.trainer, confirmation_status='Confirmed')
        GroupCoordinator.objects.create(group=cls.group, coordinator=cls.coordinator)
        cls.setting = RewardSetting.objects.create(category='Trainer', hourly_rate=100,
            max_amount_monthly=200)
        cls.statement = RewardStatement.objects.create(category='Trainer', year=2026, month=1)
        cls.officer = make_user('reward_calc', make_role('RewardCalc', [Caps.PORTAL, Caps.TRAINING_REWARDS]))
        cls.approver = make_user('reward_calc_approve', make_role('RewardCalcApprove', [Caps.PORTAL, Caps.TRAINING_APPROVE]))

    def session(self, day='2026-01-05', start='09:00', end='11:00', *, executed=True, group=None):
        group = group or self.group
        event_day, _ = EventDay.objects.get_or_create(group=group, date=day)
        return EventSession.objects.create(day=event_day, title='جلسة مكافأة', trainer=self.trainer,
            start_time=start, end_time=end, execution_status='Executed' if executed else 'Pending')

    def url(self):
        return reverse('training:reward_statement_detail', args=[self.statement.pk])

    def test_day_bracket_rate_applies_to_all_counted_days(self):
        from training.views.rewards import calculate_reward
        policy = {'method': 'DayTiers', 'tiers': [
            {'from': 1, 'to': 5, 'rate': '100'}, {'from': 6, 'to': 10, 'rate': '150'}]}
        for days, amount, count in [(0, 0, 0), (1, 100, 1), (5, 500, 5), (6, 900, 6),
                                    (7, 1050, 7), (10, 1500, 10), (12, 1500, 10)]:
            with self.subTest(days=days):
                result = calculate_reward(policy, 0, days)
                self.assertEqual(result[0], amount)
                self.assertEqual(result[2], count)
                self.assertEqual(result[3]['excluded_days'], days - count)

    def test_monthly_amount_cap_uses_execution_dates_not_group_end(self):
        from training.views.rewards import reward_calculation
        self.session()
        self.session(day='2026-01-06', end='12:00')
        self.session(day='2026-02-01')
        policy, lines, _ = reward_calculation(self.statement)
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]['hours'], 5)
        self.assertEqual(lines[0]['capped_hours'], 5)
        self.assertEqual(lines[0]['amount'], 200)
        self.assertEqual(lines[0]['days'], 2)

    def test_monthly_cap_across_groups_uses_exact_actual_time(self):
        from training.models import GroupTrainer
        from training.views.rewards import reward_calculation
        other = EventGroup.objects.create(event=self.event, name='أخرى', start_date='2026-01-01',
                                          end_date='2026-01-31', status=Statuses.COMPLETED)
        GroupTrainer.objects.create(group=other, trainer=self.trainer, confirmation_status='Confirmed')
        session = self.session()
        EventSession.objects.filter(pk=session.pk).update(actual_start_time='09:05', actual_end_time='10:00')
        self.session(group=other, start='10:00', end='11:30')
        line, = reward_calculation(self.statement)[1]
        self.assertEqual(line['hours'], Decimal('2.42'))
        self.assertEqual(line['calculation']['amount_before_cap'], '241.67')
        self.assertEqual(line['amount'], 200)
        self.assertEqual(line['days'], 1)

    def test_edited_amounts_block_submission_and_approval(self):
        self.session()
        self.client.force_login(self.officer)
        self.client.post(self.url(), {'action': 'generate'})
        self.statement.lines.update(amount=500)
        self.client.post(self.url(), {'action': 'submit'})
        self.statement.refresh_from_db()
        self.assertEqual(self.statement.status, Statuses.DRAFT)
        self.client.post(self.url(), {'action': 'generate'})
        self.client.post(self.url(), {'action': 'submit'})
        RewardStatement.objects.filter(pk=self.statement.pk).update(total_amount=500)
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'approve'})
        self.statement.refresh_from_db()
        self.assertEqual(self.statement.status, Statuses.PENDING_APPROVAL)

    def test_unexecuted_sessions_are_excluded(self):
        from training.views.rewards import reward_calculation
        self.session(day='2026-01-06', executed=False)
        self.assertEqual(reward_calculation(self.statement)[1], [])

    def test_coordinator_repeated_day_and_overlapping_hours_are_not_paid_twice(self):
        from training.models import GroupCoordinator, RewardSetting
        from training.views.rewards import reward_calculation
        self.statement.category = 'Coordinator'
        RewardSetting.objects.create(category='Coordinator', calculation_method='DayTiers',
            day_tiers=[{'from': 1, 'to': 2, 'rate': '150'}])
        other = EventGroup.objects.create(event=self.event, name='مجموعة أخرى',
            start_date='2026-01-01', end_date='2026-02-05', status=Statuses.COMPLETED)
        GroupCoordinator.objects.create(group=other, coordinator=self.coordinator)
        self.session(start='09:00', end='11:00')
        self.session(start='10:00', end='12:00', group=other)
        line = reward_calculation(self.statement)[1][0]
        self.assertEqual(line['hours'], 3)
        self.assertEqual(line['days'], 1)
        self.assertEqual(line['amount'], 150)

    def test_settings_reject_duplicate_category_and_invalid_brackets(self):
        from django.core.exceptions import ValidationError
        from training.models import RewardSetting
        overlapping = RewardSetting(category='Trainer', hourly_rate=50, max_amount_monthly=100)
        with self.assertRaises(ValidationError):
            overlapping.full_clean()
        for tiers in [[{'from': 2, 'to': 5, 'rate': '100'}],
                      [{'from': 1, 'to': 5, 'rate': '-10'}],
                      [{'from': 1, 'to': 5, 'rate': 'NaN'}],
                      [{'from': 1, 'to': 5, 'rate': '100'}, {'from': 5, 'to': 8, 'rate': '150'}]]:
            setting = RewardSetting(category='Coordinator', calculation_method='DayTiers', day_tiers=tiers)
            with self.subTest(tiers=tiers), self.assertRaises(ValidationError):
                setting.full_clean()

    def test_stale_sources_block_submission_and_regeneration_is_idempotent(self):
        session = self.session()
        self.client.force_login(self.officer)
        self.client.post(self.url(), {'action': 'generate'})
        self.client.post(self.url(), {'action': 'generate'})
        self.assertEqual(self.statement.lines.count(), 1)
        session.end_time = '13:00'
        session.save(update_fields=['end_time'])
        self.client.post(self.url(), {'action': 'submit'})
        self.statement.refresh_from_db()
        self.assertEqual(self.statement.status, Statuses.DRAFT)
        self.client.post(self.url(), {'action': 'generate'})
        self.client.post(self.url(), {'action': 'submit'})
        self.statement.refresh_from_db()
        self.assertEqual(self.statement.status, Statuses.PENDING_APPROVAL)

    def test_missing_setting_does_not_erase_previous_calculation(self):
        self.session()
        self.client.force_login(self.officer)
        self.client.post(self.url(), {'action': 'generate'})
        self.setting.active = False
        self.setting.save(update_fields=['active'])
        self.client.post(self.url(), {'action': 'generate'})
        self.assertEqual(self.statement.lines.count(), 1)
        self.assertEqual(self.statement.lines.get().amount, 200)

    def test_saved_report_exports_without_recalculating(self):
        self.session()
        self.client.force_login(self.officer)
        self.client.post(self.url(), {'action': 'generate'})
        response = self.client.get(self.url())
        self.assertContains(response, 'مستحقات الأفراد')
        self.assertContains(response, '02:00:00')
        self.assertNotContains(response, 'تقارير يومية معتمدة')
        self.assertContains(response, 'عرض التفاصيل')
        response = self.client.get(self.url(), {'format': 'xlsx'})
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content))
        self.assertEqual(workbook['المكافآت']['I3'].value, 200)
        self.assertEqual(workbook['مصادر الحساب'].max_row, 2)
        response = self.client.get(self.url(), {'format': 'pdf'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_daily_policy_is_saved_from_readable_tier_inputs(self):
        from training.models import RewardSetting
        self.client.force_login(self.officer)
        response = self.client.post(reverse('training:reward_setting_create'), {
            'category': 'Coordinator', 'calculation_method': 'DayTiers',
            'active': 'on',
            'tier_from': ['1', '6'], 'tier_to': ['5', '10'], 'tier_rate': ['100', '150'],
        })
        self.assertEqual(response.status_code, 302)
        setting = RewardSetting.objects.get(category='Coordinator')
        self.assertEqual(setting.day_tiers[1], {'from': '6', 'to': '10', 'rate': '150'})
        response = self.client.get(reverse('training:reward_setting_edit', args=[setting.pk]))
        self.assertContains(response, 'data-reward-tier-rows')
        self.assertNotContains(response, 'name="max_hours_monthly"')
        self.assertNotContains(response, 'name="effective_from"')
        self.assertNotContains(response, 'name="effective_to"')

    def test_hourly_policy_requires_positive_amount_cap(self):
        self.client.force_login(self.officer)
        response = self.client.post(reverse('training:reward_setting_create'), {
            'category': 'Coordinator', 'calculation_method': 'Hourly', 'hourly_rate': '100',
            'max_amount_monthly': '0', 'active': 'on'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'حدًا أقصى موجبًا')

    def test_database_rejects_second_setting_even_if_first_is_inactive(self):
        from django.db import IntegrityError, transaction
        from training.models import RewardSetting
        self.setting.active = False
        self.setting.save(update_fields=['active'])
        with self.assertRaises(IntegrityError), transaction.atomic():
            RewardSetting.objects.create(category='Trainer', hourly_rate=50, max_amount_monthly=100)
        self.assertEqual(RewardSetting.objects.filter(category='Trainer').count(), 1)

    def test_approved_statement_is_immutable_and_preserves_policy(self):
        self.session()
        self.client.force_login(self.officer)
        self.client.post(self.url(), {'action': 'generate'})
        self.client.post(self.url(), {'action': 'submit'})
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'approve'})
        self.statement.refresh_from_db()
        self.assertEqual(self.statement.status, Statuses.APPROVED)
        self.setting.hourly_rate = 300
        self.setting.save(update_fields=['hourly_rate'])
        self.client.force_login(self.officer)
        self.client.post(self.url(), {'action': 'generate'})
        self.statement.refresh_from_db()
        self.assertEqual(self.statement.policy_snapshot['rate'], '100.00')
        self.assertEqual(self.statement.lines.get().amount, 200)


class RewardAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = make_user(
            'viewer', make_role('Viewer', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_REPORTS]),
        )
        cls.cost_officer = make_user(
            'cost', make_role('CostOfficer', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_REWARDS]),
        )

    def test_viewer_without_reward_capability_is_denied(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse('training:rewards')).status_code, 403)
        self.assertEqual(self.client.get(reverse('training:reward_settings')).status_code, 403)

    def test_cost_officer_reaches_rewards(self):
        self.client.force_login(self.cost_officer)
        self.assertEqual(self.client.get(reverse('training:rewards')).status_code, 200)
        self.assertEqual(self.client.get(reverse('training:reward_settings')).status_code, 200)


class AttendanceWorkflowTests(TestCase):
    def test_attendance_sheet_has_no_approval_fields(self):
        fields = {field.name for field in AttendanceSheet._meta.get_fields()}
        self.assertTrue({'status', 'approved_by', 'approved_at'}.isdisjoint(fields))

    def test_attendance_workspace_never_creates_records_on_get(self):
        self.client.force_login(self.officer)
        url = reverse('training:group_workspace', args=[self.group.pk])
        response = self.client.get(url, {'tab': 'attendance', 'day': self.day.pk})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(AttendanceSheet.objects.exists())
        self.assertFalse(AttendanceRecord.objects.exists())
        self.assertNotContains(response, 'اعتماد الكشف')
        self.assertNotContains(response, 'إعادة لمسودة')
        self.assertNotContains(response, 'name="action" value="approve"')
        self.assertContains(response, 'data-modal="attendance-person"')

    def test_legacy_approval_actions_are_not_accepted(self):
        self.client.force_login(self.officer)
        for action in ('approve', 'reopen', 'correct', 'correct-record'):
            with self.subTest(action=action):
                response = self.post_record(action=action, reason='إجراء قديم')
                self.assertEqual(response.status_code, 403)
        self.assertFalse(AttendanceSheet.objects.exists())
        self.assertFalse(AttendanceRecord.objects.exists())

    def test_editing_saved_attendance_recalculates_without_another_step(self):
        self.client.force_login(self.officer)
        self.assertEqual(self.post_record().status_code, 302)
        self.assertEqual(self.post_record(status='Absent').status_code, 302)
        record = AttendanceRecord.objects.get(employee_file_number='200')
        self.assertEqual(record.actual_hours, 0)
        result = TrainingResult.objects.get(group=self.group, employee_file_number='200')
        self.assertEqual(result.attendance_percent, 0)

    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(name='برنامج حضور', suggested_hours=6)
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='حدث حضور', status=Statuses.IN_PROGRESS,
            start_date='2026-01-01', end_date='2026-01-01',
        )
        cls.group = EventGroup.objects.create(
            event=cls.event, name='مجموعة', start_date='2026-01-01', end_date='2026-01-01', capacity=10,
        )
        cls.day = EventDay.objects.create(group=cls.group, date='2026-01-01')
        EventSession.objects.create(
            day=cls.day, title='جلسة', start_time='09:00', end_time='12:00',
            execution_status='Executed', counts_as_training=True,
        )
        cls.nomination = Nomination.objects.create(
            event=cls.event, group=cls.group, employee_file_number='200',
            employee_name='متدرب اختبار', status='Confirmed',
        )
        cls.officer = make_user(
            'ops', make_role('Ops', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_OPERATIONS]),
        )

    def url(self):
        return reverse('training:attendance', args=[self.group.pk])

    def post_record(self, **overrides):
        payload = {
            'day': self.day.pk, 'action': 'save-record', 'nomination': self.nomination.pk,
            'status': 'Present', 'check_in': '09:00', 'check_out': '12:00',
        }
        payload.update(overrides)
        return self.client.post(self.url(), payload)

    def test_saving_attendance_updates_results_immediately(self):
        self.client.force_login(self.officer)
        response = self.post_record()
        self.assertEqual(response.status_code, 302)
        record = AttendanceRecord.objects.get(employee_file_number='200')
        self.assertEqual(record.status, 'Present')
        self.assertEqual(record.actual_hours, 3)
        result = TrainingResult.objects.get(group=self.group, employee_file_number='200')
        self.assertEqual(result.attendance_percent, 100)

    def test_bulk_save_counts_without_approval(self):
        self.client.force_login(self.officer)
        response = self.client.post(self.url(), {
            'day': self.day.pk, 'action': 'save',
            f'nom_{self.nomination.pk}_status': 'Present',
            f'nom_{self.nomination.pk}_check_in': '09:00',
            f'nom_{self.nomination.pk}_check_out': '12:00',
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(AttendanceRecord.objects.filter(employee_file_number='200').exists())
        self.assertEqual(
            TrainingResult.objects.get(group=self.group, employee_file_number='200').attendance_percent, 100)

    def test_partial_attendance_requires_both_times(self):
        self.client.force_login(self.officer)
        response = self.post_record(status='Partial', check_out='')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(AttendanceRecord.objects.exists())

    def test_attendance_locked_after_result_is_approved(self):
        TrainingResult.objects.create(
            event=self.event, group=self.group, employee_file_number='200',
            employee_name='متدرب اختبار', status='Passed', approved=True,
        )
        self.client.force_login(self.officer)
        response = self.post_record()
        self.assertEqual(response.status_code, 302)
        self.assertFalse(AttendanceRecord.objects.exists())

    def test_delete_record_recalculates_results(self):
        sheet = AttendanceSheet.objects.create(group=self.group, day=self.day)
        AttendanceRecord.objects.create(
            sheet=sheet, nomination=self.nomination, employee_file_number='200',
            employee_name='متدرب اختبار', status='Present', actual_hours=3,
            check_in='09:00', check_out='12:00',
        )
        self.client.force_login(self.officer)
        response = self.client.post(self.url(), {
            'day': self.day.pk, 'action': 'delete-record', 'nomination': self.nomination.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.assertFalse(AttendanceRecord.objects.exists())
        self.assertEqual(
            TrainingResult.objects.get(group=self.group, employee_file_number='200').attendance_percent, 0)

    def test_viewer_cannot_save_attendance(self):
        viewer = make_user('viewer', make_role('Viewer', [Caps.PORTAL, Caps.TRAINING_VIEW]))
        self.client.force_login(viewer)
        response = self.post_record()
        self.assertEqual(response.status_code, 403)


class ResultsAttendanceConsistencyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(
            name='برنامج اتساق', suggested_hours=6, pass_method='AttendanceAndExam',
            min_attendance_percent=50, pass_score=50)
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='حدث اتساق', status=Statuses.IN_PROGRESS,
            start_date='2026-02-01', end_date='2026-02-02', target_count=2,
        )
        cls.group = EventGroup.objects.create(
            event=cls.event, name='مجموعة اتساق', start_date='2026-02-01',
            end_date='2026-02-02', capacity=10,
        )
        cls.day = EventDay.objects.create(group=cls.group, date='2026-02-01')
        EventSession.objects.create(
            day=cls.day, title='جلسة', start_time='09:00', end_time='12:00',
            execution_status='Executed', counts_as_training=True,
        )
        cls.nomination = Nomination.objects.create(
            event=cls.event, group=cls.group, employee_file_number='300',
            employee_name='متدرب اتساق', status='Confirmed',
        )
        cls.test = AssessmentTest.objects.create(
            group=cls.group, name='اختبار اتساق', test_date='2026-02-01',
            max_score=100, pass_score=50, weight=100)
        cls.assessor = make_user('assessor-consistency', make_role(
            'ConsistencyAssessor',
            [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_ASSESSMENT]))
        cls.coordinator = make_user('coordinator-tests', make_role(
            'ConsistencyCoordinator',
            [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_OPERATIONS, Caps.TRAINING_RESULTS_ENTER],
            scope=Role.SCOPE_ORG))
        cls.coordinator.employee_file_number = 'COORD-300'
        cls.coordinator.save(update_fields=['employee_file_number'])
        GroupCoordinator.objects.create(
            group=cls.group, coordinator_file_number='COORD-300', name='منسق اتساق')

    def attendance_sheet(self):
        sheet = AttendanceSheet.objects.create(group=self.group, day=self.day)
        AttendanceRecord.objects.create(
            sheet=sheet, nomination=self.nomination, employee_file_number='300',
            employee_name='متدرب اتساق', status='Present', actual_hours=3,
            check_in='09:00', check_out='12:00',
        )

    def test_pass_method_controls_attendance_and_score_independently(self):
        from .views.operations import calculate_group_results, result_certificate_type
        self.client.force_login(self.assessor)
        self.program.pass_method = 'Exam'
        self.program.save()
        self.client.post(reverse('training:scores', args=[self.test.pk]),
                         {f'score_{self.nomination.pk}': '50'})
        result = self.group.results.get()
        self.assertEqual(result.status, 'Passed')
        self.assertEqual(result_certificate_type(result, self.program), 'Pass')
        self.program.pass_method = 'AttendanceAndExam'
        self.program.save()
        calculate_group_results(self.group)
        self.assertEqual(self.group.results.get().status, 'PendingReview')
        self.attendance_sheet()
        calculate_group_results(self.group)
        self.assertEqual(self.group.results.get().status, 'Passed')
        self.program.pass_score = 51
        self.program.save()
        calculate_group_results(self.group)
        self.assertEqual(self.group.results.get().status, 'Failed')
        self.program.pass_method = 'Attendance'
        self.program.save()
        calculate_group_results(self.group)
        self.assertEqual(self.group.results.get().status, 'Passed')

    def test_practical_requires_practical_test_and_explicit_threshold(self):
        from .views.operations import calculate_group_results
        self.program.pass_method = 'Practical'
        self.program.save()
        self.client.force_login(self.assessor)
        self.client.post(reverse('training:scores', args=[self.test.pk]),
                         {f'score_{self.nomination.pk}': '80'})
        self.assertEqual(self.group.results.get().status, 'PendingReview')
        self.test.test_type = 'Practical'
        self.test.save()
        calculate_group_results(self.group)
        self.assertEqual(self.group.results.get().status, 'Passed')
        self.program.pass_score = None
        self.program.save()
        calculate_group_results(self.group)
        self.assertEqual(self.group.results.get().status, 'PendingReview')

    def test_results_search_beyond_first_500(self):
        TrainingResult.objects.bulk_create([
            TrainingResult(event=self.event, group=self.group, employee_name=f'User{i:03}',
                           employee_file_number=f'U{i:03}') for i in range(501)])
        self.client.force_login(self.assessor)
        for route, pk in [('group_workspace', self.group.pk), ('event_detail', self.event.pk)]:
            url = reverse('training:' + route, args=[pk])
            page = self.client.get(url, {'tab': 'results', 'section': 'results', 'page': 11})
            self.assertContains(page, 'User500')
            page = self.client.get(url, {'tab': 'results', 'section': 'results', 'search': 'U500'})
            self.assertEqual(page.context['results'].paginator.count, 1)
            self.assertContains(page, 'User500')

    def test_direct_results_approval_and_reversal_refresh_transfer(self):
        from .views.operations import recalculate_attendance
        self.attendance_sheet()
        recalculate_attendance(self.group)
        result = self.group.results.get()
        self.assertEqual(result.status, 'PendingReview')
        self.client.force_login(self.assessor)
        scores = reverse('training:scores', args=[self.test.pk])
        self.client.post(scores, {f'score_{self.nomination.pk}': '0'})
        result.refresh_from_db()
        self.assertEqual(result.status, 'Failed')
        approver = make_user('direct-approval', make_role('DirectApproval', [
            Caps.TRAINING_VIEW, Caps.TRAINING_APPROVE, Caps.TRAINING_ASSESSMENT]))
        self.client.force_login(approver)
        url = reverse('training:event_detail', args=[self.event.pk])
        page = self.client.get(url, {'tab': 'results'})
        self.assertContains(page, 'value="approve-results"', count=1)
        self.assertNotContains(page, 'value="submit-results"')
        self.client.post(url, {'action': 'approve-results'})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.COMPLETED)
        self.assertFalse(self.event.certificates.exists())
        self.client.post(url, {'action': 'undo', 'reason': 'تصحيح'})
        self.assertEqual(result.sap_logs.get().status, 'Skipped')
        self.client.post(scores, {f'score_{self.nomination.pk}': '85'})
        self.client.post(url, {'action': 'approve-results'})
        log = result.sap_logs.get()
        self.assertEqual(log.status, 'Pending')
        self.assertEqual(log.payload['score'], '85.00')
        log.status = 'Sent'
        log.save()
        self.client.post(url, {'action': 'undo', 'reason': 'تعديل'})
        result.refresh_from_db()
        self.assertTrue(result.approved)

    def test_required_exam_cannot_be_omitted(self):
        from .views.operations import recalculate_attendance
        self.test.delete()
        self.attendance_sheet()
        recalculate_attendance(self.group)
        self.assertEqual(self.group.results.get().status, 'PendingReview')

    def test_coordinator_scope_does_not_extend_to_sibling_group(self):
        other = EventGroup.objects.create(event=self.event, name='other',
                                          start_date='2026-02-01', end_date='2026-02-02')
        self.client.force_login(self.coordinator)
        for route in ('group_workspace', 'attendance', 'day_execution'):
            self.assertEqual(self.client.get(reverse('training:' + route, args=[other.pk])).status_code, 403)

    def test_scores_calculation_uses_saved_attendance(self):
        self.attendance_sheet()
        self.client.force_login(self.assessor)
        response = self.client.post(
            reverse('training:scores', args=[self.test.pk]),
            {f'score_{self.nomination.pk}': '80'})
        self.assertEqual(response.status_code, 302)
        result = TrainingResult.objects.get(group=self.group, employee_file_number='300')
        self.assertEqual(result.attendance_percent, 100)
        self.assertEqual(result.final_score, 80)
        self.assertEqual(result.status, 'Passed')
        self.assertNotEqual(result.fail_reason, 'تخلف عن الحضور')

    def test_presence_without_scheduled_hours_is_not_absent(self):
        program = TrainingProgram.objects.create(
            name='برنامج بلا جلسات', suggested_hours=6,
            pass_method='Attendance', min_attendance_percent=50)
        event = TrainingEvent.objects.create(
            program=program, name='حدث بلا جلسات', status=Statuses.IN_PROGRESS,
            start_date='2026-03-01', end_date='2026-03-01', target_count=1,
        )
        group = EventGroup.objects.create(
            event=event, name='مجموعة بلا جلسات', start_date='2026-03-01',
            end_date='2026-03-01', capacity=5,
        )
        day = EventDay.objects.create(group=group, date='2026-03-01')
        nomination = Nomination.objects.create(
            event=event, group=group, employee_file_number='301',
            employee_name='متدرب بلا جلسات', status='Confirmed')
        sheet = AttendanceSheet.objects.create(group=group, day=day)
        AttendanceRecord.objects.create(
            sheet=sheet, nomination=nomination, employee_file_number='301',
            employee_name='متدرب بلا جلسات', status='Present')

        from .views.operations import calculate_group_results
        calculate_group_results(group)

        result = TrainingResult.objects.get(group=group, employee_file_number='301')
        self.assertEqual(result.attendance_percent, 100)
        self.assertEqual(result.status, 'Passed')
        self.assertNotEqual(result.fail_reason, 'تخلف عن الحضور')

    def test_group_tests_tab_offers_scores_only(self):
        self.client.force_login(self.coordinator)
        response = self.client.get(
            reverse('training:group_workspace', args=[self.group.pk]),
            {'tab': 'tests', 'test': self.test.pk})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'name="score_{self.nomination.pk}"')
        self.assertNotContains(response, 'إضافة اختبار')
        self.assertNotContains(response, reverse('training:assessment_edit', args=[self.test.pk]))
        self.assertNotContains(response, reverse('training:assessment_delete', args=[self.test.pk]))

    def test_coordinator_cannot_use_test_management_endpoints(self):
        self.client.force_login(self.coordinator)
        self.assertEqual(
            self.client.get(reverse('training:assessment_create')).status_code, 403)
        self.assertEqual(
            self.client.get(reverse('training:assessment_edit', args=[self.test.pk])).status_code, 403)
        self.assertEqual(
            self.client.get(reverse('training:assessment_delete', args=[self.test.pk])).status_code, 403)

    def test_event_manager_group_tab_hides_test_management(self):
        manager = make_user('event-manager-tests', make_role(
            'EventManagerTests',
            [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_EVENTS]))
        self.client.force_login(manager)
        response = self.client.get(
            reverse('training:group_workspace', args=[self.group.pk]),
            {'tab': 'tests', 'test': self.test.pk})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'إضافة اختبار')
        self.assertNotContains(response, reverse('training:assessment_edit', args=[self.test.pk]))


class CertificateRevokeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(name='برنامج شهادة', suggested_hours=6)
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='حدث شهادة', status=Statuses.COMPLETED,
            start_date='2026-01-01', end_date='2026-01-02',
        )
        cls.group = EventGroup.objects.create(
            event=cls.event, name='مجموعة', start_date='2026-01-01', end_date='2026-01-02', capacity=10,
        )
        cls.result = TrainingResult.objects.create(
            event=cls.event, group=cls.group, employee_file_number='300',
            employee_name='حاصل على شهادة', status='Passed', approved=True,
        )
        cls.certificate = Certificate.objects.create(
            result=cls.result, event=cls.event, group=cls.group, employee_file_number='300',
            employee_name='حاصل على شهادة', program_name='برنامج شهادة', event_code=cls.event.code,
            group_name=cls.group.name, from_date='2026-01-01', to_date='2026-01-02', hours=6,
            code='CERT-TEST-300',
        )
        cls.approver = make_user(
            'approver', make_role('Approver', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_APPROVE]),
        )
        cls.viewer = make_user('viewer', make_role('Viewer', [Caps.PORTAL, Caps.TRAINING_VIEW]))

    def url(self):
        return reverse('training:certificate_revoke', args=[self.certificate.pk])

    def test_revoke_requires_reason(self):
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'reason': '  '})
        self.certificate.refresh_from_db()
        self.assertFalse(self.certificate.revoked)

    def test_approver_can_revoke_certificate(self):
        self.client.force_login(self.approver)
        self.assertEqual(self.client.get(self.url()).status_code, 200)
        response = self.client.post(self.url(), {'reason': 'إصدار خاطئ'})
        self.assertEqual(response.status_code, 302)
        self.certificate.refresh_from_db()
        self.assertTrue(self.certificate.revoked)
        self.assertEqual(self.certificate.revoke_reason, 'إصدار خاطئ')
        self.assertEqual(self.certificate.revoked_by, self.approver.username)
        self.assertIsNotNone(self.certificate.revoked_at)

    def test_viewer_cannot_revoke_certificate(self):
        self.client.force_login(self.viewer)
        response = self.client.post(self.url(), {'reason': 'غير مصرح'})
        self.assertEqual(response.status_code, 403)
        self.certificate.refresh_from_db()
        self.assertFalse(self.certificate.revoked)


class NominationApologyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(name='برنامج اعتذار')
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='حدث اعتذار', status=Statuses.OPEN_NOMINATION,
            start_date='2026-06-01', end_date='2026-06-02',
        )
        cls.group = EventGroup.objects.create(
            event=cls.event, name='مجموعة', start_date='2026-06-01', end_date='2026-06-02', capacity=10,
        )
        cls.nomination = Nomination.objects.create(
            event=cls.event, group=cls.group, employee_file_number='400',
            employee_name='مرشح', org_unit_code='A', org_unit_name='إدارة أ', status='Confirmed',
        )
        cls.employee_user = User.objects.create_user(
            username='nominee', password='Str0ngPass!2026', employee_file_number='400',
        )
        cls.employee_user.roles.add(
            make_role('Employee', [Caps.PORTAL, Caps.TRAINING_VIEW], scope=Role.SCOPE_ORG))
        cls.manager = make_user(
            'manager',
            make_role('NominationManager', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NOMINATIONS]),
        )
        Employee.objects.create(
            file_number='401', full_name='البديل', org_unit_code='A', org_unit_name='إدارة أ',
        )

    def url(self):
        return reverse('training:nomination_apology', args=[self.nomination.pk])

    def test_nominee_submits_withdrawal_request(self):
        self.client.force_login(self.employee_user)
        self.assertEqual(self.client.get(self.url()).status_code, 200)
        response = self.client.post(self.url(), {
            'type': 'Apology', 'reason': 'Work', 'notes': 'ظرف طارئ',
        })
        self.assertEqual(response.status_code, 302)
        apology = NominationApology.objects.get(nomination=self.nomination)
        self.assertEqual(apology.status, Statuses.PENDING_APPROVAL)
        self.assertEqual(apology.reason, 'Work')
        self.nomination.refresh_from_db()
        self.assertEqual(self.nomination.status, 'Confirmed')

    def test_duplicate_pending_request_is_blocked(self):
        NominationApology.objects.create(
            event=self.event, nomination=self.nomination, reason='Health',
            status=Statuses.PENDING_APPROVAL,
        )
        self.client.force_login(self.employee_user)
        self.client.post(self.url(), {'type': 'Apology', 'reason': 'Work'})
        self.assertEqual(
            NominationApology.objects.filter(nomination=self.nomination).count(), 1)

    def test_employee_cannot_request_substitution(self):
        self.client.force_login(self.employee_user)
        response = self.client.post(self.url(), {
            'type': 'Substitution', 'reason': 'Work', 'substitute_file_number': '401',
        })
        self.assertEqual(response.status_code, 403)
        self.assertFalse(NominationApology.objects.filter(nomination=self.nomination).exists())

    def test_manager_can_request_substitution(self):
        self.client.force_login(self.manager)
        self.client.post(self.url(), {
            'type': 'Substitution', 'reason': 'Travel', 'substitute_file_number': '401',
        })
        apology = NominationApology.objects.get(nomination=self.nomination)
        self.assertEqual(apology.type, 'Substitution')
        self.assertEqual(apology.substitute_name, 'البديل')

    def test_unrelated_user_is_denied(self):
        outsider = make_user(
            'outsider',
            make_role('Outsider', [Caps.PORTAL, Caps.TRAINING_VIEW], scope=Role.SCOPE_ORG))
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(self.url()).status_code, 403)


class NominationLifecycleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(name='برنامج ترشيحات')
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='حدث ترشيحات', status=Statuses.OPEN_NOMINATION,
            start_date='2026-07-01', end_date='2026-07-03',
        )
        cls.group = EventGroup.objects.create(
            event=cls.event, name='مجموعة ترشيحات', start_date='2026-07-01',
            end_date='2026-07-03', capacity=10,
        )
        cls.request_row = NominationRequest.objects.create(
            event=cls.event, org_unit_code='A', org_unit_name='إدارة أ',
            manager_username='manager', requested_count=2,
        )
        for number, name in (('500', 'موظف أ'), ('501', 'موظف ب'), ('502', 'موظف ج')):
            Employee.objects.create(
                file_number=number, full_name=name, org_unit_code='A', org_unit_name='إدارة أ')
        cls.manager = make_user(
            'manager',
            make_role('ManagerRole', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NOMINATIONS]))
        cls.delegate_user = make_user(
            'delegate', make_role('DelegateRole', [Caps.PORTAL, Caps.TRAINING_VIEW]))
        cls.approver = make_user(
            'approver',
            make_role('ApproverRole', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_APPROVE]))

    def test_nomination_list_exposes_work_filters_and_back_context(self):
        self.client.force_login(self.manager)

        listing = self.client.get(reverse('training:nominations'))
        self.assertContains(listing, 'فلاتر سريعة')
        self.assertContains(listing, 'مفتوحة')

        detail = self.client.get(self.detail_url(), {'from': reverse('training:nominations')})
        self.assertContains(detail, 'العودة إلى مهام الترشيح')

    def detail_url(self):
        return reverse('training:nomination_detail', args=[self.request_row.pk])

    def event_url(self):
        return reverse('training:event_detail', args=[self.event.pk])

    def create_delegation(self, quota=1, username='delegate'):
        self.client.force_login(self.manager)
        self.client.post(self.detail_url(), {
            'action': 'delegate', 'username': username, 'quota': quota,
        })
        return NominationRequestDelegate.objects.get(request=self.request_row, username=username)

    def add_nomination(self, file_number='500'):
        return self.client.post(self.detail_url(), {
            'action': 'add', 'employee_file_number': file_number, 'group': self.group.pk,
        })

    def make_nomination(self, file_number='500', status='Confirmed', group=None):
        employee = Employee.objects.get(file_number=file_number)
        return Nomination.objects.create(
            event=self.event, group=group or self.group,
            employee_file_number=employee.file_number, employee_name=employee.full_name,
            org_unit_code=employee.org_unit_code, org_unit_name=employee.org_unit_name,
            status=status,
        )

    def make_apology(self, nomination, **kwargs):
        return NominationApology.objects.create(
            event=self.event, nomination=nomination, reason='Work', **kwargs)

    def test_delegate_nominates_within_quota(self):
        delegation = self.create_delegation(quota=1)
        self.client.force_login(self.delegate_user)
        self.assertEqual(self.add_nomination('500').status_code, 302)
        nomination = Nomination.objects.get(event=self.event, employee_file_number='500')
        self.assertEqual(nomination.request_delegate_id, delegation.pk)
        delegation.refresh_from_db()
        self.assertEqual(delegation.status, 'Completed')
        self.assertEqual(self.add_nomination('501').status_code, 403)
        self.assertEqual(Nomination.objects.filter(event=self.event).count(), 1)

    def test_delegate_cannot_confirm_or_cancel(self):
        self.create_delegation()
        nomination = self.make_nomination()
        self.client.force_login(self.delegate_user)
        response = self.client.post(self.detail_url(), {
            'action': 'confirm', 'nomination': nomination.pk,
        })
        self.assertEqual(response.status_code, 403)
        response = self.client.post(self.detail_url(), {
            'action': 'cancel', 'nomination': nomination.pk,
        })
        self.assertEqual(response.status_code, 403)

    def test_revoked_delegate_loses_access(self):
        delegation = self.create_delegation()
        self.client.force_login(self.manager)
        self.client.post(self.detail_url(), {
            'action': 'revoke-delegate', 'delegate': delegation.pk,
        })
        delegation.refresh_from_db()
        self.assertEqual(delegation.status, 'Revoked')
        self.client.force_login(self.delegate_user)
        self.assertEqual(self.client.get(self.detail_url()).status_code, 403)

    def test_request_completes_when_quota_is_filled(self):
        self.request_row.requested_count = 1
        self.request_row.save(update_fields=['requested_count'])
        self.client.force_login(self.manager)
        self.add_nomination('500')
        self.request_row.refresh_from_db()
        self.assertEqual(self.request_row.status, 'Completed')

    def test_manager_completes_and_reopens_request(self):
        from core.services import notify
        pending = notify(self.manager, 'Nominate', category='Action',
                         subject_type='NominationRequest', subject_id=self.request_row.pk)
        self.client.force_login(self.manager)
        self.client.post(self.detail_url(), {'action': 'complete'})
        self.request_row.refresh_from_db()
        self.assertEqual(self.request_row.status, 'Completed')
        pending.refresh_from_db()
        self.assertIsNotNone(pending.completed_at)
        self.client.post(self.detail_url(), {'action': 'reopen'})
        self.request_row.refresh_from_db()
        self.assertEqual(self.request_row.status, Statuses.OPEN)
        self.assertIsNone(self.request_row.completed_at)

    def test_approver_accepts_apology(self):
        nomination = self.make_nomination()
        apology = self.make_apology(nomination)
        self.client.force_login(self.approver)
        self.client.post(self.event_url(), {'action': 'approve-apology', 'apology': apology.pk})
        apology.refresh_from_db()
        nomination.refresh_from_db()
        self.assertEqual(apology.status, Statuses.APPROVED)
        self.assertEqual(nomination.status, 'Apology')
        self.assertIsNone(Nomination.objects.filter(original_nomination=nomination).first())

    def test_rejection_requires_reason(self):
        nomination = self.make_nomination()
        apology = self.make_apology(nomination)
        self.client.force_login(self.approver)
        self.client.post(self.event_url(), {'action': 'reject-apology', 'apology': apology.pk})
        apology.refresh_from_db()
        self.assertEqual(apology.status, Statuses.PENDING_APPROVAL)
        self.client.post(self.event_url(), {
            'action': 'reject-apology', 'apology': apology.pk, 'reason': 'الطلب غير مكتمل',
        })
        apology.refresh_from_db()
        nomination.refresh_from_db()
        self.assertEqual(apology.status, Statuses.REJECTED)
        self.assertEqual(nomination.status, 'Confirmed')

    def test_substitution_creates_replacement_nomination(self):
        nomination = self.make_nomination('500')
        apology = self.make_apology(
            nomination, type='Substitution', substitute_file_number='501',
            substitute_name='موظف ب')
        self.client.force_login(self.approver)
        self.client.post(self.event_url(), {'action': 'approve-apology', 'apology': apology.pk})
        nomination.refresh_from_db()
        apology.refresh_from_db()
        self.assertEqual(nomination.status, 'Apology')
        self.assertEqual(apology.status, Statuses.APPROVED)
        replacement = Nomination.objects.get(event=self.event, employee_file_number='501')
        self.assertEqual(replacement.status, 'Confirmed')
        self.assertEqual(replacement.original_nomination_id, nomination.pk)

    def test_substitution_blocked_when_substitute_already_nominated(self):
        nomination = self.make_nomination('500')
        self.make_nomination('501', status='Pending')
        apology = self.make_apology(
            nomination, type='Substitution', substitute_file_number='501',
            substitute_name='موظف ب')
        self.client.force_login(self.approver)
        self.client.post(self.event_url(), {'action': 'approve-apology', 'apology': apology.pk})
        nomination.refresh_from_db()
        apology.refresh_from_db()
        self.assertEqual(nomination.status, 'Confirmed')
        self.assertEqual(apology.status, Statuses.PENDING_APPROVAL)
        self.assertFalse(Nomination.objects.filter(
            event=self.event, employee_file_number='501', original_nomination__isnull=False).exists())

    def test_non_approver_cannot_review_apology(self):
        nomination = self.make_nomination()
        apology = self.make_apology(nomination)
        self.client.force_login(self.manager)
        response = self.client.post(
            self.event_url(), {'action': 'approve-apology', 'apology': apology.pk})
        self.assertEqual(response.status_code, 403)
        apology.refresh_from_db()
        self.assertEqual(apology.status, Statuses.PENDING_APPROVAL)

    def test_manager_detail_page_renders(self):
        self.create_delegation()
        self.make_apology(self.make_nomination())
        self.client.force_login(self.manager)
        response = self.client.get(self.detail_url())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'التفويضات')
        self.assertContains(response, 'طلبات الاعتذار')

    def test_event_nominations_tab_renders_for_approver(self):
        self.make_apology(self.make_nomination())
        self.client.force_login(self.approver)
        response = self.client.get(self.event_url(), {'tab': 'nominations', 'section': 'apologies'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'طلبات الاعتذار والاستبدال')


class EventChangeRequestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(name='برنامج تعديل')
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='حدث تعديل', status=Statuses.APPROVED,
            start_date='2026-08-01', end_date='2026-08-05', target_count=10,
        )
        cls.group = EventGroup.objects.create(
            event=cls.event, name='مجموعة', start_date='2026-08-01',
            end_date='2026-08-05', capacity=10,
        )
        cls.officer = make_user(
            'officer', make_role('OfficerRole', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_EVENTS]))
        cls.approver = make_user(
            'approver2',
            make_role('ApproverRole2', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_APPROVE]))

    def url(self, event=None):
        return reverse('training:event_detail', args=[(event or self.event).pk])

    def test_request_change_creates_pending_record(self):
        self.client.force_login(self.officer)
        response = self.client.post(self.url(), {
            'action': 'request-change', 'reason': 'تمديد المدة',
            'start_date': '2026-07-31', 'end_date': '2026-08-07', 'target_count': '12',
        })
        self.assertEqual(response.status_code, 302)
        change = EventChangeRequest.objects.get(event=self.event)
        self.assertEqual(change.status, Statuses.PENDING_APPROVAL)
        self.assertEqual(change.start_date.isoformat(), '2026-07-31')
        self.assertEqual(change.target_count, 12)

    def test_change_requires_reason(self):
        self.client.force_login(self.officer)
        self.client.post(self.url(), {'action': 'request-change'})
        self.assertFalse(EventChangeRequest.objects.filter(event=self.event).exists())

    def test_approver_applies_change(self):
        change = EventChangeRequest.objects.create(
            event=self.event, reason='تعديل', start_date='2026-07-30',
            end_date='2026-08-09', target_count=15, status=Statuses.PENDING_APPROVAL,
        )
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'approve-change', 'change': change.pk})
        self.event.refresh_from_db()
        change.refresh_from_db()
        self.assertEqual(self.event.start_date.isoformat(), '2026-07-30')
        self.assertEqual(self.event.target_count, 15)
        self.assertEqual(change.status, Statuses.APPROVED)

    def test_reject_requires_reason(self):
        change = EventChangeRequest.objects.create(
            event=self.event, reason='تعديل', status=Statuses.PENDING_APPROVAL)
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'reject-change', 'change': change.pk})
        change.refresh_from_db()
        self.assertEqual(change.status, Statuses.PENDING_APPROVAL)
        self.client.post(self.url(), {
            'action': 'reject-change', 'change': change.pk, 'reason': 'غير مبرر'})
        change.refresh_from_db()
        self.assertEqual(change.status, Statuses.REJECTED)
        self.assertIn('غير مبرر', change.reason)

    def test_undo_approval_returns_event_to_pending(self):
        TrainingEvent.objects.filter(pk=self.event.pk).update(status=Statuses.APPROVED)
        EventStateHistory.objects.create(
            event=self.event, from_status=Statuses.PENDING_APPROVAL,
            to_status=Statuses.APPROVED, actor='approver')
        self.client.force_login(self.approver)

        response = self.client.post(self.url(), {'action': 'undo', 'reason': 'اعتماد بالخطأ'})

        self.assertEqual(response.status_code, 302)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.PENDING_APPROVAL)
        latest = self.event.history.first()
        self.assertEqual(latest.from_status, Statuses.APPROVED)
        self.assertEqual(latest.to_status, Statuses.PENDING_APPROVAL)
        self.assertEqual(latest.reason, 'اعتماد بالخطأ')

    def test_repeated_undo_reaches_draft_without_bouncing_forward(self):
        from training.views.events import event_undo_rule
        EventStateHistory.objects.create(event=self.event, from_status=Statuses.DRAFT,
                                         to_status=Statuses.PENDING_APPROVAL, actor='officer')
        EventStateHistory.objects.create(event=self.event, from_status=Statuses.PENDING_APPROVAL,
                                         to_status=Statuses.APPROVED, actor='approver')
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'undo', 'reason': 'تصحيح'})
        self.event.refresh_from_db()
        self.assertEqual(event_undo_rule(self.event)['target'], Statuses.DRAFT)
        self.client.force_login(self.officer)
        self.client.post(self.url(), {'action': 'undo', 'reason': 'تصحيح البيانات'})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.DRAFT)
        self.assertIsNone(event_undo_rule(self.event))

    def test_undo_requires_reason(self):
        EventStateHistory.objects.create(event=self.event, from_status=Statuses.PENDING_APPROVAL,
                                         to_status=Statuses.APPROVED, actor='approver')
        self.client.force_login(self.approver)
        self.client.post(self.url(), {'action': 'undo'})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.APPROVED)

    def test_full_recorded_workflow_can_return_to_first_step(self):
        stages = [Statuses.DRAFT, Statuses.PENDING_APPROVAL, Statuses.APPROVED,
                  Statuses.OPEN_NOMINATION, Statuses.CLOSED_NOMINATION, Statuses.IN_PROGRESS,
                  Statuses.PENDING_RESULTS, Statuses.COMPLETED, Statuses.CLOSED]
        for before, after in zip(stages, stages[1:]):
            EventStateHistory.objects.create(event=self.event, from_status=before,
                                             to_status=after, actor='workflow-test')
        self.event.status = stages[-1]
        self.event.save(update_fields=['status'])
        self.approver.is_superuser = True
        self.approver.save(update_fields=['is_superuser'])
        self.client.force_login(self.approver)
        for expected in reversed(stages[:-1]):
            with self.subTest(expected=expected):
                response = self.client.post(self.url(), {'action': 'undo', 'reason': 'تصحيح مسار'})
                self.assertEqual(response.status_code, 302)
                self.event.refresh_from_db()
                self.assertEqual(self.event.status, expected)

    def test_cancel_rejects_execution_evidence(self):
        day = EventDay.objects.create(group=self.group, date='2026-08-01')
        EventSession.objects.create(day=day, title='جلسة منفذة', execution_status='Executed')
        self.client.force_login(self.officer)
        self.client.post(self.url(), {'action': 'cancel', 'reason': 'إعادة تخطيط'})
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.APPROVED)

    def test_closed_event_rejects_child_deletion(self):
        self.event.status = Statuses.CLOSED
        self.event.save(update_fields=['status'])
        self.client.force_login(self.officer)
        self.client.post(reverse('training:event_item_delete', args=[self.event.pk, 'group', self.group.pk]))
        self.assertTrue(EventGroup.objects.filter(pk=self.group.pk).exists())

    def test_group_delete_preserves_nested_schedule(self):
        EventDay.objects.create(group=self.group, date='2026-08-01')
        self.client.force_login(self.officer)
        self.client.post(reverse('training:event_item_delete', args=[self.event.pk, 'group', self.group.pk]))
        self.assertTrue(EventGroup.objects.filter(pk=self.group.pk).exists())

    def test_undo_requires_matching_capability(self):
        TrainingEvent.objects.filter(pk=self.event.pk).update(status=Statuses.APPROVED)
        EventStateHistory.objects.create(
            event=self.event, from_status=Statuses.PENDING_APPROVAL,
            to_status=Statuses.APPROVED, actor='approver')
        self.client.force_login(self.officer)

        response = self.client.post(self.url(), {'action': 'undo'})

        self.assertEqual(response.status_code, 403)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.APPROVED)

    def test_undo_without_recent_transition_is_rejected(self):
        TrainingEvent.objects.filter(pk=self.event.pk).update(status=Statuses.APPROVED)
        self.client.force_login(self.approver)

        response = self.client.post(self.url(), {'action': 'undo'}, follow=True)

        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Statuses.APPROVED)
        self.assertContains(response, 'لا يوجد إجراء قابل للتراجع')

    def test_event_copy_action_is_removed(self):
        self.client.force_login(self.officer)

        response = self.client.post(self.url(), {'action': 'copy'})

        self.assertEqual(response.status_code, 403)
        self.assertEqual(TrainingEvent.objects.count(), 1)

    def test_history_tab_renders_change_requests(self):
        self.client.force_login(self.officer)
        response = self.client.get(self.url(), {'tab': 'history'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'طلبات تعديل الحدث')


class GroupOperationsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(name='برنامج تشغيل')
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='حدث تشغيل', status=Statuses.IN_PROGRESS,
            start_date='2026-09-01', end_date='2026-09-02', target_count=5,
        )
        cls.group = EventGroup.objects.create(
            event=cls.event, name='مجموعة تشغيل', start_date='2026-09-01',
            end_date='2026-09-02', capacity=10,
        )
        cls.day = EventDay.objects.create(group=cls.group, date='2026-09-01')
        EventSession.objects.create(
            day=cls.day, title='جلسة', start_time='09:00', end_time='12:00', counts_as_training=True)
        cls.nomination = Nomination.objects.create(
            event=cls.event, group=cls.group, employee_file_number='600',
            employee_name='متدرب تشغيل', status='Confirmed',
        )
        sheet = AttendanceSheet.objects.create(group=cls.group, day=cls.day)
        AttendanceRecord.objects.create(
            sheet=sheet, nomination=cls.nomination, employee_file_number='600',
            employee_name='متدرب تشغيل', status='Present', actual_hours=3,
        )
        TrainingResult.objects.create(
            event=cls.event, group=cls.group, employee_file_number='600',
            employee_name='متدرب تشغيل', attendance_percent=100,
        )
        cls.operator = make_user(
            'operator',
            make_role('OperatorRole', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_OPERATIONS]))
        cls.viewer = make_user(
            'viewer', make_role('ViewerRole', [Caps.PORTAL, Caps.TRAINING_VIEW]))

    def url(self):
        return reverse('training:event_detail', args=[self.event.pk])

    def test_save_readiness(self):
        self.client.force_login(self.operator)
        self.client.post(self.url(), {
            'action': 'save-readiness', 'group': self.group.pk,
            'hall_ready': 'on', 'equipment_ready': 'on', 'notes': 'جاهزة',
        })
        readiness = GroupReadiness.objects.get(group=self.group)
        self.assertTrue(readiness.hall_ready)
        self.assertTrue(readiness.equipment_ready)
        self.assertFalse(readiness.trainer_ready)

    def test_add_and_resolve_issue(self):
        self.client.force_login(self.operator)
        self.client.post(self.url(), {
            'action': 'add-issue', 'group': self.group.pk, 'category': 'Hall',
            'description': 'تكييف القاعة لا يعمل',
        })
        issue = GroupIssue.objects.get(group=self.group)
        self.assertEqual(issue.status, 'Open')
        self.client.post(self.url(), {
            'action': 'resolve-issue', 'issue': issue.pk, 'resolution': 'تم الإصلاح'})
        issue.refresh_from_db()
        self.assertEqual(issue.status, 'Resolved')
        self.assertEqual(issue.resolution, 'تم الإصلاح')

    def test_followup_query_count_does_not_grow_per_group(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        self.client.force_login(self.operator)
        self.client.get(self.url(), {'tab': 'operations'})
        counts = []
        for size in (1, 10, 50):
            for number in range(self.event.groups.count(), size):
                EventGroup.objects.create(event=self.event, name=f'G-{number}',
                                          start_date=self.group.start_date, end_date=self.group.end_date)
            with CaptureQueriesContext(connection) as queries:
                page = self.client.get(self.url(), {'tab': 'operations'})
            self.assertEqual(page.status_code, 200)
            counts.append(len(queries))
        self.assertLessEqual(max(counts) - min(counts), 3, counts)

    def test_reschedule_moves_session_but_keeps_attendance(self):
        self.client.force_login(self.operator)
        target = timezone.localdate() + timedelta(days=5)
        self.group.end_date = target
        self.group.save()
        session = self.day.sessions.get()
        payload = {'day': self.day.pk, 'action': 'session', 'session': session.pk,
                   'execution_status': 'Rescheduled', 'rescheduled_date': target.isoformat(),
                   'unexecuted_reason': 'تغيير الموعد'}
        url = reverse('training:day_execution', args=[self.group.pk])
        day = EventDay.objects.create(group=self.group, date=target)
        clash = EventSession.objects.create(day=day, title='تعارض', start_time='10:00', end_time='11:00')
        self.client.post(url, payload)
        session.refresh_from_db()
        self.assertEqual(session.day_id, self.day.pk)
        clash.delete()
        self.client.post(url, payload)
        session.refresh_from_db()
        self.assertEqual(session.day_id, day.pk)
        self.assertEqual(session.execution_status, 'Pending')
        self.assertEqual(self.day.attendance_sheets.get().records.count(), 1)
        self.assertFalse(day.attendance_sheets.exists())

    def test_completion_report_uses_metrics(self):
        self.client.force_login(self.operator)
        from .views.operations import group_completion_metrics
        self.assertEqual(group_completion_metrics(self.group)['actual_hours'], 0)
        self.day.sessions.update(execution_status='Executed')
        self.client.post(self.url(), {
            'action': 'submit-completion', 'group': self.group.pk, 'notes': 'مكتمل'})
        report = GroupCompletionReport.objects.get(group=self.group)
        self.assertEqual(report.trainees_count, 1)
        self.assertEqual(report.attendance_percent, 100)
        self.assertEqual(report.actual_hours, 3)

    def test_viewer_cannot_manage_operations(self):
        self.client.force_login(self.viewer)
        response = self.client.post(self.url(), {
            'action': 'save-readiness', 'group': self.group.pk})
        self.assertEqual(response.status_code, 403)
        self.assertFalse(GroupReadiness.objects.filter(group=self.group).exists())

    def test_operations_list_limits_org_scoped_user_to_unit_events(self):
        unit = OrgUnit.objects.create(code='OPS-UNIT', name='وحدة تنفيذ')
        EventTargetUnit.objects.create(
            event=self.event, org_unit_code=unit.code, org_unit_name=unit.name, required_count=5)
        other_event = TrainingEvent.objects.create(
            program=self.program, name='حدث خارج النطاق', status=Statuses.IN_PROGRESS,
            start_date='2026-09-01', end_date='2026-09-02', target_count=5,
        )
        EventGroup.objects.create(
            event=other_event, name='مجموعة خارج النطاق', start_date='2026-09-01',
            end_date='2026-09-02', capacity=10,
        )
        coordinator = make_user(
            'coordinator-scope',
            make_role('CoordinatorScope',
                      [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_OPERATIONS],
                      scope=Role.SCOPE_ORG))
        coordinator.org_unit = unit
        coordinator.save(update_fields=['org_unit'])
        self.client.force_login(coordinator)

        response = self.client.get(reverse('training:operations'), {'work': 'all'})

        names = [row.name for row in response.context['object_list']]
        self.assertIn(self.group.name, names)
        self.assertNotIn('مجموعة خارج النطاق', names)

    def test_operations_list_exposes_work_filters(self):
        self.client.force_login(self.operator)
        response = self.client.get(reverse('training:operations'), {'work': 'all'})
        self.assertContains(response, 'فلاتر سريعة')
        self.assertContains(response, 'جارية اليوم')

    def test_operations_tab_renders(self):
        self.client.force_login(self.operator)
        response = self.client.get(self.url(), {'tab': 'operations'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'تنفيذ جلسات اليوم')
        response = self.client.get(self.url(), {'tab': 'operations', 'section': 'readiness'})
        self.assertContains(response, 'جاهزية المجموعات')
        response = self.client.get(self.url(), {'tab': 'operations', 'section': 'completion'})
        self.assertContains(response, 'تقارير الإتمام')


class AssessmentManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(name='برنامج اختبارات')
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='حدث اختبارات', status=Statuses.IN_PROGRESS,
            start_date='2026-10-01', end_date='2026-10-02',
        )
        cls.group = EventGroup.objects.create(
            event=cls.event, name='مجموعة اختبار', start_date='2026-10-01',
            end_date='2026-10-02', capacity=10,
        )
        cls.test = AssessmentTest.objects.create(group=cls.group, name='اختبار تحريري')
        cls.assessor = make_user(
            'assessor',
            make_role('AssessorRole', [Caps.PORTAL, Caps.TRAINING_VIEW,
                                       Caps.TRAINING_EVENTS, Caps.TRAINING_ASSESSMENT]))
        cls.viewer = make_user(
            'viewer2', make_role('ViewerRole2', [Caps.PORTAL, Caps.TRAINING_VIEW]))

    def edit_url(self):
        return reverse('training:assessment_edit', args=[self.test.pk])

    def delete_url(self):
        return reverse('training:assessment_delete', args=[self.test.pk])

    def test_edit_page_renders_and_updates(self):
        self.client.force_login(self.assessor)
        self.assertEqual(self.client.get(self.edit_url()).status_code, 200)
        response = self.client.post(self.edit_url(), {
            'group': self.group.pk, 'name': 'اختبار معدل', 'test_type': 'Practical',
            'max_score': '50', 'pass_score': '25', 'weight': '100', 'max_attempts': '1',
        })
        self.assertEqual(response.status_code, 302)
        self.test.refresh_from_db()
        self.assertEqual(self.test.name, 'اختبار معدل')
        self.assertEqual(self.test.test_type, 'Practical')

    def test_delete_confirm_then_delete(self):
        self.client.force_login(self.assessor)
        self.assertEqual(self.client.get(self.delete_url()).status_code, 200)
        response = self.client.post(self.delete_url())
        self.assertEqual(response.status_code, 302)
        self.assertFalse(AssessmentTest.objects.filter(pk=self.test.pk).exists())

    def test_viewer_cannot_edit(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(self.edit_url()).status_code, 403)

    def test_assessor_cannot_calculate_results_outside_organizational_scope(self):
        outsider_unit = OrgUnit.objects.create(code='OUTSIDE-ASSESSOR', name='وحدة خارج النطاق')
        scoped_role = make_role(
            'ScopedAssessorRole',
            [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_ASSESSMENT],
            scope=Role.SCOPE_ORG,
        )
        outsider = make_user('outside_assessor', scoped_role)
        outsider.org_unit = outsider_unit
        outsider.save(update_fields=['org_unit'])
        Nomination.objects.create(
            event=self.event, group=self.group, employee_file_number='ASSESS-1',
            employee_name='متدرب', status='Confirmed')
        self.client.force_login(outsider)

        response = self.client.post(
            reverse('training:calculate_results', args=[self.test.pk]))

        self.assertEqual(response.status_code, 403)
        self.assertFalse(TrainingResult.objects.filter(
            event=self.event, employee_file_number='ASSESS-1').exists())


class TrainingRegistrationFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(name='برنامج تسجيل مباشر')
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='دورة تسجيل مباشر', status=Statuses.OPEN_NOMINATION,
            start_date='2026-11-01', end_date='2026-11-02', target_count=10,
        )
        cls.group = EventGroup.objects.create(
            event=cls.event, name='مجموعة تسجيل مباشر', start_date='2026-11-01',
            end_date='2026-11-02', capacity=10,
        )
        cls.other_group = EventGroup.objects.create(
            event=cls.event, name='مجموعة أخرى', start_date='2026-11-01',
            end_date='2026-11-02', capacity=10,
        )
        cls.category = TrainingCategory.objects.create(name='تصنيف خارجي')
        cls.employee = Employee.objects.create(
            file_number='810', full_name='موظف خارجي', job_title='أخصائي',
            org_unit_code='U810', org_unit_name='وحدة التدريب',
        )
        cls.manager = make_user(
            'registration-manager',
            make_role('RegistrationManager', [
                Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_REGISTRATIONS]),
        )
        cls.viewer = make_user(
            'registration-viewer',
            make_role('RegistrationViewer', [Caps.PORTAL, Caps.TRAINING_VIEW]),
        )
        cls.employee_user = User.objects.create_user(
            username='employee-810', password='Str0ngPass!2026', employee_file_number='810')
        cls.employee_user.roles.add(
            make_role('EmployeeRole', [Caps.PORTAL, Caps.TRAINING_VIEW]))

    def test_internal_registration_is_saved_and_nominated_directly(self):
        self.client.force_login(self.manager)

        response = self.client.post(reverse('training:registration_create'), {
            'employee_file_number': '810', 'event': self.event.pk,
            'group': self.group.pk, 'justification': 'ترشيح إداري',
        })

        self.assertEqual(response.status_code, 302)
        row = IndividualTrainingRequest.objects.get(employee_file_number='810')
        self.assertEqual(row.status, Statuses.APPROVED)
        self.assertEqual(row.employee_name, 'موظف خارجي')
        self.assertEqual(row.org_unit_code, 'U810')
        nomination = Nomination.objects.get(event=self.event, employee_file_number='810')
        self.assertEqual(nomination.status, 'Confirmed')
        self.assertEqual(nomination.group, self.group)
        self.assertEqual(row.nomination_id, nomination.pk)
        record = self.client.get(reverse('training:employee_trainings', args=['810']))
        self.assertContains(record, 'دورة تسجيل مباشر')

    def test_registration_requires_group_when_event_has_multiple_groups(self):
        self.client.force_login(self.manager)

        response = self.client.post(reverse('training:registration_create'), {
            'employee_file_number': '810', 'event': self.event.pk,
        })

        self.assertEqual(response.status_code, 200)
        self.assertFalse(IndividualTrainingRequest.objects.exists())
        self.assertContains(response, 'حدد المجموعة')

    def test_registration_updates_existing_cancelled_nomination(self):
        Nomination.objects.create(
            event=self.event, group=self.other_group, employee_file_number='810',
            employee_name='موظف خارجي', status='Cancelled',
        )
        self.client.force_login(self.manager)

        response = self.client.post(reverse('training:registration_create'), {
            'employee_file_number': '810', 'event': self.event.pk,
            'group': self.group.pk,
        })

        self.assertEqual(response.status_code, 302)
        nomination = Nomination.objects.get(event=self.event, employee_file_number='810')
        self.assertEqual(nomination.status, 'Confirmed')
        self.assertEqual(nomination.group, self.group)

    def test_registration_waitlists_when_group_is_full(self):
        other_employee = Employee.objects.create(
            file_number='811', full_name='موظف آخر', org_unit_code='U810',
            org_unit_name='وحدة التدريب',
        )
        self.group.capacity = 1
        self.group.save(update_fields=['capacity'])
        Nomination.objects.create(
            event=self.event, group=self.group, employee_file_number=other_employee.file_number,
            employee_name=other_employee.full_name, status='Confirmed',
        )
        self.client.force_login(self.manager)

        response = self.client.post(reverse('training:registration_create'), {
            'employee_file_number': '810', 'event': self.event.pk,
            'group': self.group.pk,
        })

        self.assertEqual(response.status_code, 302)
        nomination = Nomination.objects.get(event=self.event, employee_file_number='810')
        self.assertEqual(nomination.status, 'Waitlist')
        self.assertTrue(nomination.is_waitlist)

    def test_registration_rejects_group_from_another_event(self):
        other_event = TrainingEvent.objects.create(
            program=self.program, name='حدث آخر', status=Statuses.OPEN_NOMINATION,
            start_date='2026-12-01', end_date='2026-12-02',
        )
        other_group = EventGroup.objects.create(
            event=other_event, name='مجموعة حدث آخر', start_date='2026-12-01',
            end_date='2026-12-02', capacity=5,
        )
        self.client.force_login(self.manager)

        response = self.client.post(reverse('training:registration_create'), {
            'employee_file_number': '810', 'event': self.event.pk,
            'group': other_group.pk,
        })

        self.assertEqual(response.status_code, 200)
        self.assertFalse(IndividualTrainingRequest.objects.exists())
        self.assertContains(response, 'لا تتبع الحدث')

    def test_external_course_is_saved_as_training_record(self):
        self.client.force_login(self.manager)

        response = self.client.post(reverse('training:external_training_create'), {
            'employee_file_number': '810', 'course_name': 'دورة خارجية',
            'provider': 'جهة خارجية', 'category': self.category.pk,
            'start_date': '2026-10-01', 'end_date': '2026-10-05',
            'duration_hours': '20', 'location': 'القاهرة',
            'delivery_mode': 'InPerson', 'result': 'Passed',
        })

        self.assertEqual(response.status_code, 302)
        row = ExternalTrainingRequest.objects.get(employee_file_number='810')
        self.assertEqual(row.status, Statuses.APPROVED)
        self.assertEqual(row.employee_name, 'موظف خارجي')
        self.assertTrue(SapTransferLog.objects.filter(
            source='ExternalTraining', source_id=row.pk).exists())
        record = self.client.get(reverse('training:employee_trainings', args=['810']))
        self.assertContains(record, 'دورة خارجية')

    def _external_row(self):
        self.client.force_login(self.manager)
        self.client.post(reverse('training:external_training_create'), {
            'employee_file_number': '810', 'course_name': 'دورة خارجية',
            'provider': 'جهة خارجية', 'category': self.category.pk,
            'start_date': '2026-10-01', 'end_date': '2026-10-05',
            'duration_hours': '20', 'location': 'القاهرة',
            'delivery_mode': 'InPerson', 'result': 'Passed',
        })
        return ExternalTrainingRequest.objects.get(employee_file_number='810')

    def test_external_course_can_be_edited_and_cancelled(self):
        row = self._external_row()
        edit_url = reverse('training:external_training_edit', args=[row.pk])
        cancel_url = reverse('training:external_training_cancel', args=[row.pk])

        response = self.client.post(edit_url, {
            'employee_file_number': '810', 'course_name': 'دورة محدثة',
            'provider': 'جهة جديدة', 'category': self.category.pk,
            'start_date': '2026-10-01', 'end_date': '2026-10-06',
            'duration_hours': '24', 'location': 'الإسكندرية',
            'delivery_mode': 'Online', 'result': 'AttendanceOnly',
            'justification': 'تعديل المدة',
        })

        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.course_name, 'دورة محدثة')
        self.assertEqual(row.delivery_mode, 'Online')
        log = SapTransferLog.objects.get(source='ExternalTraining', source_id=row.pk)
        self.assertEqual(log.payload['program'], 'دورة محدثة')
        self.assertEqual(float(log.payload['hours']), 24.0)

        response = self.client.post(cancel_url)
        self.assertEqual(response.status_code, 302)
        row.refresh_from_db()
        self.assertEqual(row.status, Statuses.CANCELLED)
        log.refresh_from_db()
        self.assertEqual(log.status, 'Skipped')
        # السجل الملغى لا يقبل تعديلًا
        self.assertEqual(self.client.post(edit_url, {
            'employee_file_number': '810', 'course_name': 'x',
            'category': self.category.pk, 'start_date': '2026-10-01',
            'end_date': '2026-10-02', 'delivery_mode': 'InPerson', 'result': 'Passed',
        }).status_code, 403)

    def test_external_course_edit_requires_registrations_scope(self):
        row = self._external_row()
        edit_url = reverse('training:external_training_edit', args=[row.pk])
        cancel_url = reverse('training:external_training_cancel', args=[row.pk])

        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(edit_url).status_code, 403)
        self.assertEqual(self.client.post(cancel_url).status_code, 403)
        row.refresh_from_db()
        self.assertEqual(row.status, Statuses.APPROVED)

    def test_employee_training_record_is_visible_to_owner_and_manager(self):
        self.client.force_login(self.manager)
        self.assertEqual(
            self.client.get(reverse('training:employee_trainings', args=['810'])).status_code, 200)

        self.client.force_login(self.employee_user)
        self.assertEqual(
            self.client.get(reverse('training:employee_trainings', args=['810'])).status_code, 200)

    def test_employee_training_record_is_denied_to_unrelated_viewer(self):
        self.client.force_login(self.viewer)

        response = self.client.get(reverse('training:employee_trainings', args=['810']))

        self.assertEqual(response.status_code, 403)

    def test_employee_training_record_requires_login(self):
        response = self.client.get(reverse('training:employee_trainings', args=['810']))

        self.assertEqual(response.status_code, 302)

    def test_employee_training_record_is_scoped_for_out_of_scope_manager(self):
        other_unit = OrgUnit.objects.create(code='U999', name='وحدة خارج النطاق')
        scoped = make_user(
            'registration-scoped',
            make_role('RegistrationScoped', [
                Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_REGISTRATIONS],
                scope=Role.SCOPE_ORG),
        )
        scoped.org_unit = other_unit
        scoped.save(update_fields=['org_unit'])
        self.client.force_login(scoped)

        response = self.client.get(reverse('training:employee_trainings', args=['810']))

        self.assertEqual(response.status_code, 403)

    def test_registration_forms_open_without_review_actions(self):
        self.client.force_login(self.manager)

        internal = self.client.get(reverse('training:registration_create'))
        external = self.client.get(reverse('training:external_registrations'))

        self.assertEqual(internal.status_code, 200)
        self.assertEqual(external.status_code, 200)
        self.assertNotContains(internal, 'اعتماد أو رفض')
        self.assertNotContains(external, 'اعتماد أو رفض')

    def test_registration_forms_use_sap_employee_picker_fields(self):
        self.client.force_login(self.manager)

        for url_name in ('training:registration_create', 'training:external_training_create'):
            response = self.client.get(reverse(url_name))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, 'name="employee_file_number"')
            self.assertContains(response, 'name="employee_name"')

    def test_registration_form_prefills_employee_from_record_link(self):
        self.client.force_login(self.manager)

        response = self.client.get(
            reverse('training:registration_create'), {'employee_file_number': '810'})

        self.assertContains(response, 'value="810"')
        self.assertContains(response, 'value="موظف خارجي"')

    def test_group_attendance_has_no_add_participant_action(self):
        """المشاركون يُدارون من الترشيحات — تسجيل الحضور لا يعرض زر إضافة مشارك."""
        workspace = reverse('training:group_workspace', args=[self.group.pk])
        self.client.force_login(self.manager)
        response = self.client.get(workspace, {'tab': 'attendance'})
        self.assertNotContains(response, 'registrations/new')
        self.assertNotContains(response, 'إضافة مشارك')

        self.client.force_login(self.viewer)
        denied = self.client.get(workspace, {'tab': 'attendance'})
        self.assertNotContains(denied, 'إضافة مشارك')

    def test_external_registration_has_no_attachment_field(self):
        self.client.force_login(self.manager)

        response = self.client.get(reverse('training:external_training_create'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'name="attachment"')
        self.assertContains(response, 'مكان انعقاد التدريب')


class TrainingRoleWorkspaceTests(TestCase):
    """مسارات العمل حسب أدوار التشغيل الفعلية، لا حساب مدير المنظومة فقط."""

    @classmethod
    def setUpTestData(cls):
        cls.role_specs = {spec['code']: spec for spec in ROLES}
        cls.program = TrainingProgram.objects.create(name='برنامج الأدوار')
        cls.org = OrgUnit.objects.create(code='ROLE-ORG', name='وحدة الأدوار')
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='حدث الأدوار', status=Statuses.OPEN_NOMINATION,
            start_date='2026-10-01', end_date='2026-10-02', target_count=5,
        )
        EventTargetUnit.objects.create(
            event=cls.event, org_unit_code=cls.org.code, org_unit_name=cls.org.name,
            required_count=5,
        )
        cls.group = EventGroup.objects.create(
            event=cls.event, name='مجموعة الأدوار', start_date='2026-10-01',
            end_date='2026-10-02', capacity=10,
        )
        EventDay.objects.create(group=cls.group, date='2026-10-01')
        Nomination.objects.create(
            event=cls.event, group=cls.group, employee_file_number='700',
            employee_name='متدرب الأدوار', org_unit_code=cls.org.code,
            org_unit_name=cls.org.name, status='Confirmed',
        )
        NominationRequest.objects.create(
            event=cls.event, org_unit_code=cls.org.code, org_unit_name=cls.org.name,
            manager_username='role-unit-manager', requested_count=5,
        )

    def make_role_user(self, code, username):
        spec = self.role_specs[code]
        role = make_role(f'{code}-{username}', spec['capabilities'],
                         modules=spec['modules'], scope=spec['scope'])
        user = make_user(username, role)
        if spec['scope'] == Role.SCOPE_ORG:
            user.org_unit = self.org
            user.save(update_fields=['org_unit'])
        return user

    def test_unit_manager_reaches_nomination_requests_and_registrations(self):
        self.client.force_login(self.make_role_user('UnitManager', 'role-unit-manager'))

        nominations = self.client.get(reverse('training:nominations'))
        self.assertEqual(nominations.status_code, 200)
        self.assertContains(nominations, 'مهام الترشيح')
        self.assertEqual(self.client.get(reverse('training:registration_create')).status_code, 200)

    def test_coordinator_reaches_operations_of_own_unit_only(self):
        self.client.force_login(self.make_role_user('Coordinator', 'role-coordinator'))

        response = self.client.get(reverse('training:operations'), {'work': 'all'})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'تنسيق التدريب')
        self.assertEqual([row.pk for row in response.context['object_list']], [self.group.pk])

    def test_trainer_reaches_event_results_tab(self):
        self.client.force_login(self.make_role_user('Trainer', 'role-trainer'))

        response = self.client.get(
            reverse('training:event_detail', args=[self.event.pk]), {'tab': 'results'})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'الاختبارات والدرجات')

    def test_results_officer_reaches_results_certificates_and_assessment(self):
        self.client.force_login(self.make_role_user('ResultsOfficer', 'role-results'))

        results = self.client.get(reverse('training:results'))
        self.assertEqual(results.status_code, 200)
        self.assertContains(results, 'النتائج والشهادات')
        self.assertEqual(self.client.get(reverse('training:certificates')).status_code, 200)
        self.assertEqual(self.client.get(reverse('training:assessment')).status_code, 200)

    def test_approval_officer_opens_pending_event_with_approval_actions(self):
        pending = TrainingEvent.objects.create(
            program=self.program, name='حدث للاعتماد', status=Statuses.PENDING_APPROVAL,
            start_date='2026-11-01', end_date='2026-11-02', target_count=5,
        )
        self.client.force_login(self.make_role_user('ApprovalOfficer', 'role-approval'))

        response = self.client.get(reverse('training:event_detail', args=[pending.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-modal="event-return"')
        self.assertEqual(self.client.get(reverse('training:operations')).status_code, 200)


class HallScheduleExportTests(TestCase):
    """جدول القاعات يعتمد تقرير «حجوزات مراكز التدريب» في التصدير والطباعة."""

    @classmethod
    def setUpTestData(cls):
        cls.center = TrainingCenter.objects.create(name='مركز جدول القاعات')
        cls.hall = Hall.objects.create(center=cls.center, name='قاعة الجدول', capacity=40)
        cls.program = TrainingProgram.objects.create(name='برنامج جدول القاعات')
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='حدث جدول القاعات', status=Statuses.APPROVED,
            start_date=date(2026, 3, 2), end_date=date(2026, 3, 3), target_count=10)
        cls.group = EventGroup.objects.create(
            event=cls.event, name='مجموعة جدول القاعات', hall=cls.hall,
            start_date=date(2026, 3, 2), end_date=date(2026, 3, 3), capacity=10)
        EventDay.objects.create(group=cls.group, date=date(2026, 3, 2))
        HallBooking.objects.create(
            hall=cls.hall, title='حجز جدول القاعات', event=cls.event, group=cls.group,
            start_at=timezone.make_aware(datetime(2026, 3, 2, 9, 0)),
            end_at=timezone.make_aware(datetime(2026, 3, 2, 12, 0)),
            expected_attendees=10, status=Statuses.APPROVED)
        cls.manager = make_user('hall-schedule-manager', make_role(
            'HallScheduleManager',
            [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_OPERATIONS]))

    def setUp(self):
        self.client.force_login(self.manager)

    def test_screen_shows_month_bookings_and_export_actions(self):
        response = self.client.get(
            reverse('training:hall_bookings'), {'month': '2026-03'})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'مجموعة جدول القاعات')
        self.assertContains(response, 'export=csv')
        self.assertContains(response, 'export=pdf')

    def test_csv_export_reuses_hall_bookings_report(self):
        response = self.client.get(
            reverse('training:hall_bookings'), {'month': '2026-03', 'export': 'csv'})

        self.assertEqual(response.status_code, 200)
        self.assertIn('text/csv', response['Content-Type'])
        self.assertIn('مجموعة جدول القاعات'.encode(), response.content)

    def test_pdf_export_matches_report_output(self):
        response = self.client.get(
            reverse('training:hall_bookings'), {'month': '2026-03', 'export': 'pdf'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))


class ReportCatalogStructureTests(SimpleTestCase):
    def test_catalog_lists_each_report_once_with_primary_reports_first(self):
        from .report_catalog import MAIN_ORDER, REPORT_DEFINITIONS, categories, definition

        groups = categories()
        keys = [report['key'] for group in groups for report in group['reports']]
        self.assertCountEqual(keys, [report['key'] for report in REPORT_DEFINITIONS])
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual([report['key'] for report in groups[0]['reports']], MAIN_ORDER)
        self.assertEqual(definition(' EVENTS ')['key'], 'events')
        self.assertIsNone(definition('unknown-report'))

    def test_report_dates_are_isolated_from_rtl_text(self):
        from .report_catalog import format_cell, format_export

        for value, expected in (
            (date(2026, 12, 13), '2026-12-13'),
            (datetime(2026, 12, 13, 9, 30), '2026-12-13 09:30'),
        ):
            with self.subTest(value=value):
                self.assertEqual(format_cell(value), f'<bdi dir="ltr">{expected}</bdi>')
                self.assertEqual(format_export(value), expected)


class ReportCatalogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org_a = OrgUnit.objects.create(code='R1', name='إدارة تقارير أ')
        cls.org_b = OrgUnit.objects.create(code='R2', name='إدارة تقارير ب')
        cls.program = TrainingProgram.objects.create(name='برنامج التقارير')
        cls.event_a = TrainingEvent.objects.create(
            program=cls.program, name='حدث تقارير أ', owner_file_number='900',
            start_date='2026-05-01', end_date='2026-05-03', target_count=20,
        )
        cls.event_b = TrainingEvent.objects.create(
            program=cls.program, name='حدث تقارير ب', owner_file_number='901',
            start_date='2026-06-01', end_date='2026-06-03', target_count=15,
        )
        cls.group_a = EventGroup.objects.create(
            event=cls.event_a, name='مجموعة تقارير أ',
            start_date='2026-05-01', end_date='2026-05-03', capacity=10,
        )
        cls.group_b = EventGroup.objects.create(
            event=cls.event_b, name='مجموعة تقارير ب',
            start_date='2026-06-01', end_date='2026-06-03', capacity=10,
        )
        cls.day_a = EventDay.objects.create(group=cls.group_a, date='2026-05-01')
        cls.nomination_a = Nomination.objects.create(
            event=cls.event_a, group=cls.group_a, employee_file_number='900',
            employee_name='متدرب أ', org_unit_code='R1', org_unit_name='إدارة تقارير أ',
            status='Confirmed',
        )
        cls.sheet_a = AttendanceSheet.objects.create(
            group=cls.group_a, day=cls.day_a,
        )
        AttendanceRecord.objects.create(
            sheet=cls.sheet_a, nomination=cls.nomination_a, employee_file_number='900',
            employee_name='متدرب أ', org_unit_code='R1', status='Present',
        )
        TrainingResult.objects.create(
            event=cls.event_a, group=cls.group_a, employee_file_number='900',
            employee_name='متدرب أ', org_unit_code='R1', status='Passed', approved=True,
        )
        EventCost.objects.create(
            event=cls.event_a, group=cls.group_a, cost_item='TrainerFees',
            estimated_total=1000, actual_cost=900,
        )
        cls.cycle = NeedsSurveyCycle.objects.create(
            name='حصر تقارير', target_year=2026,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        TrainingNeed.objects.create(
            cycle=cls.cycle, org_unit_code='R1', org_unit_name='إدارة تقارير أ',
            title='احتياج تقارير أ',
        )
        TrainingNeed.objects.create(
            cycle=cls.cycle, org_unit_code='R2', org_unit_name='إدارة تقارير ب',
            title='احتياج تقارير ب',
        )
        cls.admin = User.objects.create_superuser(
            username='report-admin', password='Str0ngPass!2026')
        cls.viewer = User.objects.create_user(
            username='report-viewer', password='Str0ngPass!2026',
            org_unit=cls.org_a, employee_file_number='900',
        )
        cls.viewer.roles.add(
            make_role('ReportViewer', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_REPORTS],
                      scope=Role.SCOPE_ORG))
        cls.outsider = User.objects.create_user(
            username='report-outsider', password='Str0ngPass!2026',
            org_unit=cls.org_a, employee_file_number='999',
        )
        cls.outsider.roles.add(
            make_role('PlainViewer', [Caps.PORTAL, Caps.TRAINING_VIEW]))

    def detail_url(self, kind, query=''):
        return reverse('training:report_kind', kwargs={'kind': kind}) + query

    def test_catalog_lists_every_report(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('training:reports'))
        self.assertEqual(response.status_code, 200)
        keys = {
            report['key']
            for section in response.context['sections']
            for report in section['reports']
        }
        self.assertGreaterEqual(len(keys), 40)
        self.assertIn('events', keys)
        self.assertIn('sap-transfers', keys)

    def test_every_report_renders_for_admin(self):
        self.client.force_login(self.admin)
        kinds = ('needs', 'plans', 'programs', 'events', 'groups', 'nominations',
                 'attendance', 'results', 'certificates', 'trainers', 'costs', 'sap-transfers')
        for kind in kinds:
            with self.subTest(kind=kind):
                response = self.client.get(self.detail_url(kind))
                self.assertEqual(response.status_code, 200)

    def test_unknown_report_is_not_found(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.detail_url('no-such-report')).status_code, 404)

    def test_events_report_respects_scope(self):
        self.client.force_login(self.viewer)
        response = self.client.get(self.detail_url('events'))
        self.assertEqual(response.status_code, 200)
        names = [cell['value'] for row in response.context['rows'] for cell in row['cells']
                 if cell['key'] == 'الحدث']
        self.assertIn('حدث تقارير أ', names)
        self.assertNotIn('حدث تقارير ب', names)

    def test_events_report_applies_status_filter(self):
        self.event_b.status = Statuses.COMPLETED
        self.event_b.save(update_fields=['status'])
        self.client.force_login(self.admin)
        response = self.client.get(self.detail_url('events', f'?status={Statuses.COMPLETED}'))
        names = [cell['value'] for row in response.context['rows'] for cell in row['cells']
                 if cell['key'] == 'الحدث']
        self.assertEqual(names, ['حدث تقارير ب'])

    def test_csv_export_has_bom_and_content(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.detail_url('events', '?export=csv'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('text/csv', response['Content-Type'])
        self.assertTrue(response.content.startswith(b'\xef\xbb\xbf'))
        self.assertIn('حدث تقارير أ'.encode(), response.content)

    def test_excel_export_contains_applied_filters(self):
        self.event_b.status = Statuses.COMPLETED
        self.event_b.save(update_fields=['status'])
        self.client.force_login(self.admin)
        response = self.client.get(
            self.detail_url('events', f'?status={Statuses.COMPLETED}&export=xlsx'))
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content))
        self.assertIn('الفلاتر المطبقة', workbook.sheetnames)
        values = [cell for row in workbook['الفلاتر المطبقة'].iter_rows(values_only=True) for cell in row]
        self.assertIn('منفذ', values)

    def test_pdf_export_returns_pdf_document(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.detail_url('results', '?export=pdf'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_export_is_audited(self):
        self.client.force_login(self.admin)
        self.client.get(self.detail_url('attendance', '?export=csv'))
        self.assertTrue(
            AuditLog.objects.filter(action='ExportReport', entity_id='attendance').exists())

    def test_user_without_capability_is_denied(self):
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.detail_url('events')).status_code, 403)


class AddedReportRegressionTests(TestCase):
    kinds = ('program-attendees', 'candidates-list', 'attendance-in-out',
             'evaluations-detailed', 'lecturer-disbursement',
             'supervision-disbursement', 'training-inquiry', 'monthly-supervision',
             'info-center-statement')

    @classmethod
    def setUpTestData(cls):
        from . import models as m
        ReportCatalogTests.setUpTestData.__func__(cls)
        Employee.objects.create(file_number='900', full_name='موظف المراجعة', org_unit_code='R1',
                                job_title='محاسب', hire_date='2020-01-01')
        Employee.objects.create(file_number='902', full_name='موظف آخر', org_unit_code='R2')
        m.TrainingResult.objects.create(event=cls.event_a, group=cls.group_a, employee_file_number='902',
            employee_name='موظف آخر', org_unit_code='R2', approved=True, status='Passed')
        m.IndividualTrainingRequest.objects.create(event=cls.event_a, group=cls.group_a,
            employee_file_number='900', employee_name='موظف المراجعة', status=Statuses.APPROVED)
        cls.template = m.EvaluationTemplate.objects.create(name='استبيان الاختبار')
        cls.question = m.EvaluationQuestion.objects.create(template=cls.template, text='السؤال الحالي', answer_type='Text')
        version = m.EvaluationTemplateVersion.objects.create(template=cls.template, version_no=1,
            questions_snapshot={'questions':[{'id':cls.question.pk, 'text':'السؤال وقت الإجابة', 'answer_type':'Text'}]})
        cls.response = m.EvaluationResponse.objects.create(template=cls.template, template_version=version,
            event=cls.event_a, group=cls.group_a, anonymous=True, responded_by='private-identity', paper_form_no='FORM-1')
        cls.answer = m.EvaluationAnswer.objects.create(response=cls.response, question=cls.question, text_value='إجابة نصية')
        m.EventSession.objects.create(day=cls.day_a, title='جلسة منفذة', start_time='09:00',
            end_time='13:00', execution_status='Executed')
        m.GroupCoordinator.objects.create(group=cls.group_a, name='منسق المراجعة', coordinator_file_number='900')
        cls.group_a.start_date = date(2026, 4, 29)
        cls.group_a.save(update_fields=['start_date'])
        previous_day = m.EventDay.objects.create(group=cls.group_a, date='2026-04-30')
        m.EventSession.objects.create(day=previous_day, title='الشهر السابق', start_time='09:00',
            end_time='12:00', execution_status='Executed')
        cls.statements = []
        for category in ('Trainer', 'Coordinator'):
            statement = m.RewardStatement.objects.create(category=category, year=2026, month=5,
                status=Statuses.APPROVED, policy_snapshot={'method':'DayTiers'})
            cls.statements.append(statement)
            for file_number, amount in [('900', 500), ('902', 700)]:
                m.RewardStatementLine.objects.create(statement=statement, file_number=file_number,
                    full_name='مستحق ' + file_number, amount=amount, hours=10, counted_days=3,
                    calculation={'sources':[{'event':cls.event_a.code, 'group':cls.group_a.code, 'date':'2026-05-01'}]})

    def rows(self, kind, params=None, user=None):
        from .report_builder import build, ReportFilters
        return build(user or self.admin, kind, ReportFilters(params or {}))

    def test_all_reports_are_linked_and_searchable(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('training:reports'))
        for kind in self.kinds:
            self.assertContains(response, reverse('training:report_kind', kwargs={'kind':kind}))
        response = self.client.get(reverse('training:reports'), {'q':'مركز المعلومات'})
        self.assertEqual(response.context['report_count'], 1)

    def test_all_render_and_export_with_populated_data(self):
        self.client.force_login(self.admin)
        for kind in self.kinds:
            for export in ('', 'csv', 'xlsx', 'pdf'):
                with self.subTest(kind=kind, export=export):
                    response = self.client.get(reverse('training:report_kind', kwargs={'kind':kind}),
                        {'year':2026, 'month':5, 'export':export})
                    self.assertEqual(response.status_code, 200)
                    if export == 'xlsx':
                        self.assertIn('البيانات', load_workbook(BytesIO(response.content)).sheetnames)
                    elif export == 'pdf':
                        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_candidate_data_and_fixed_query_count(self):
        from .report_builder import build, ReportFilters
        rows = self.rows('candidates-list')
        self.assertEqual(rows[0]['تاريخ التعيين'], date(2020, 1, 1))
        with self.assertNumQueries(2):
            build(self.admin, 'program-attendees', ReportFilters({}))

    def test_source_filter_matches_employee_and_event(self):
        self.assertEqual([r['رقم الملف'] for r in self.rows('training-inquiry', {'source':'Individual'})], ['900'])
        self.assertEqual([r['رقم الملف'] for r in self.rows('training-inquiry', {'source':'Organized'})], ['902'])
        self.assertEqual([r['رقم الملف'] for r in self.rows('training-inquiry', user=self.viewer)], ['900'])

    def test_job_filter_uses_employee_fallback(self):
        from .models import JobTitle
        job = JobTitle.objects.create(name='محاسب')
        self.assertEqual([r['رقم الملف'] for r in self.rows('training-inquiry', {'jobTitleId':job.pk})], ['900'])

    def test_survey_answer_types_frozen_question_and_anonymity(self):
        for number, text, option, expected in [(0, '', '', Decimal('0')), (None, 'ملاحظة', '', 'ملاحظة'),
                                             (None, '', 'جيد', 'جيد')]:
            with self.subTest(expected=expected):
                self.answer.number_value, self.answer.text_value, self.answer.option_value = number, text, option
                self.answer.save()
                row = self.rows('evaluations-detailed')[0]
                self.assertEqual(row['الإجابة'], expected)
                self.assertEqual(row['السؤال'], 'السؤال وقت الإجابة')
                self.assertEqual(row['رقم الاستمارة'], 'FORM-1')
                self.assertNotIn('private-identity', str(row))

    def test_attendance_report_lists_saved_records(self):
        rows = self.rows('attendance-in-out')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['المجموعة'], 'مجموعة تقارير أ')

    def test_rewards_use_saved_monthly_amounts_and_scope(self):
        for kind in ('lecturer-disbursement', 'supervision-disbursement'):
            with self.subTest(kind=kind):
                rows = self.rows(kind, {'eventId':self.event_a.pk, 'status':'Approved'}, self.viewer)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['الاستحقاق الشهري'], 500)
                self.assertEqual(rows[0]['آلية الحساب'], 'شرائح الأيام')
                self.assertEqual(self.rows(kind, {'eventId':self.event_b.pk}), [])
                self.assertEqual(self.rows(kind, {'status':'Draft'}), [])
                self.assertEqual(self.rows(kind, {'from':'2026-06-01'}), [])
                self.assertEqual(self.rows(kind, {'to':'2026-04-30'}), [])

    def test_existing_reward_report_does_not_include_other_units_lines(self):
        rows = self.rows('reward-statements', user=self.viewer)
        self.assertEqual({row['الرقم الوظيفي'] for row in rows}, {'900'})

    def test_reports_require_capability(self):
        from django.core.exceptions import PermissionDenied
        from django.test import RequestFactory
        from .views.reports import ReportDetailView
        for kind in self.kinds:
            with self.subTest(kind=kind):
                request = RequestFactory().get('/training/reports/' + kind + '/')
                request.user = self.outsider
                with self.assertRaises(PermissionDenied):
                    ReportDetailView.as_view()(request, kind=kind)

    def test_selected_event_cannot_expand_user_scope(self):
        params = {'eventId': self.event_b.pk, 'year':2026, 'month':5}
        for kind in self.kinds:
            if kind != 'training-inquiry':  # This report filters by program/employee, not event.
                with self.subTest(kind=kind):
                    self.assertEqual(self.rows(kind, params, self.viewer), [])

    def test_supervision_merges_overlapping_actual_times(self):
        EventSession.objects.create(day=self.day_a, title='جلسة متداخلة', start_time='12:00',
                                    end_time='15:00', actual_start_time='12:30', actual_end_time='13:25',
                                    execution_status='Executed')
        rows = self.rows('monthly-supervision', {'year': 2026, 'month': 5})
        self.assertEqual(rows[0]['ساعات التنفيذ المعتمد'], Decimal('4.42'))

    def test_monthly_supervision_includes_only_execution_inside_month(self):
        params = {'year':2026,'month':5}
        rows = self.rows('monthly-supervision', params)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['ساعات التنفيذ المعتمد'], 4)
        self.assertEqual(rows[0]['أيام التنفيذ المعتمد'], 1)
        self.assertEqual(self.rows('monthly-supervision', {**params, 'eventId':self.event_b.pk}), [])
        self.assertEqual(self.rows('monthly-supervision', {**params, 'orgUnitCode':'R2'}, self.viewer), [])

    def test_invalid_filters_have_clear_validation(self):
        self.client.force_login(self.admin)
        for kind, params in [('monthly-supervision', {'year':2026, 'month':13}),
                             ('candidates-list', {'from':'2026-02-30'}),
                             ('attendance-in-out', {'from':'2026-05-10','to':'2026-05-01'}),
                             ('lecturer-disbursement', {'status':'Paid'})]:
            response = self.client.get(reverse('training:report_kind', kwargs={'kind':kind}), params)
            self.assertEqual(response.status_code, 400)
            self.assertTrue(response.context['filter_error'])

    def test_groups_follow_selected_event(self):
        from .report_builder import filter_choices, ReportFilters
        from .report_catalog import definition
        fields = filter_choices(definition('program-attendees'), self.admin, ReportFilters({'eventId':self.event_a.pk}))
        groups = next(field for field in fields if field['key'] == 'groupId')
        self.assertEqual([option['value'] for option in groups['options']], [str(self.group_a.pk)])

    def test_info_center_excludes_cancelled_group_capacity(self):
        from .models import EventGroup
        EventGroup.objects.create(event=self.event_a, name='ملغاة', start_date='2026-05-01',
            end_date='2026-05-03', capacity=99, status=Statuses.CANCELLED)
        row = self.rows('info-center-statement', {'eventId':self.event_a.pk})[0]
        self.assertEqual(row['عدد المجموعات'], 1)
        self.assertEqual(row['إجمالي السعات'], 10)


class ProgramVersionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(
            name='برنامج إصدارات', suggested_days=2, suggested_hours=10,
            status=Statuses.APPROVED,
        )
        cls.admin = make_user('approver', make_role('Approver', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_MASTERS, Caps.TRAINING_APPROVE,
        ]))
        cls.viewer = make_user('program_viewer', make_role('ProgramViewer', [
            Caps.PORTAL, Caps.TRAINING_VIEW,
        ]))

    def test_approving_draft_program_saves_version(self):
        program = TrainingProgram.objects.create(name='برنامج جديد', suggested_days=1, suggested_hours=5)
        self.client.force_login(self.admin)
        response = self.client.post(reverse('training:programs_detail', args=[program.pk]),
                                    {'action': 'approve'})
        self.assertEqual(response.status_code, 302)
        program.refresh_from_db()
        self.assertEqual(program.status, Statuses.APPROVED)
        self.assertTrue(program.versions.filter(version_no=1, status=Statuses.APPROVED).exists())

    def test_editing_approved_program_creates_new_version_and_returns_to_draft(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse('training:programs_edit', args=[self.program.pk]), {
            'name': 'برنامج إصدارات محدث', 'allowed_delivery_type': 'Both',
            'suggested_days': '3', 'suggested_hours': '15', 'pass_method': 'Attendance',
            'status': 'Approved', 'change_reason': 'تحديث الأيام',
        })
        self.assertEqual(response.status_code, 302)
        self.program.refresh_from_db()
        self.assertEqual(self.program.version_no, 2)
        self.assertEqual(self.program.status, Statuses.DRAFT)
        self.assertTrue(self.program.versions.filter(version_no=1, change_reason='تحديث الأيام').exists())

    def test_viewer_cannot_approve_program(self):
        program = TrainingProgram.objects.create(name='برنامج بلا اعتماد', suggested_days=1, suggested_hours=5)
        self.client.force_login(self.viewer)
        response = self.client.post(reverse('training:programs_detail', args=[program.pk]),
                                    {'action': 'approve'})
        self.assertEqual(response.status_code, 403)
        program.refresh_from_db()
        self.assertEqual(program.status, Statuses.DRAFT)


class MaterialVersionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.material = ScientificMaterial.objects.create(name='مادة اختبار')
        cls.admin = make_user('material_admin', make_role('MaterialAdmin', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_MASTERS,
        ]))

    def test_add_and_approve_version(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        self.client.force_login(self.admin)
        detail = reverse('training:materials_detail', args=[self.material.pk])
        response = self.client.post(detail, {
            'action': 'add-version', 'version_no': '1.0', 'issue_date': '2026-02-01',
            'update_description': 'الإصدار الأول',
            'file': SimpleUploadedFile('v1.pdf', b'%PDF-1.4 test'),
        })
        self.assertEqual(response.status_code, 302)
        version = self.material.versions.get(version_no='1.0')
        self.assertEqual(version.status, Statuses.DRAFT)
        response = self.client.post(detail, {'action': 'approve-version', 'version': version.pk})
        self.assertEqual(response.status_code, 302)
        version.refresh_from_db()
        self.assertEqual(version.status, Statuses.APPROVED)
        self.assertTrue(version.approved_by)
        self.assertTrue(AuditLog.objects.filter(entity='MaterialVersion', action='Approve').exists())

    def test_approved_version_cannot_be_updated(self):
        version = self.material.versions.create(
            version_no='2.0', status=Statuses.APPROVED, approved_by='admin',
        )
        self.client.force_login(self.admin)
        self.client.post(reverse('training:materials_detail', args=[self.material.pk]), {
            'action': 'update-version', 'version': version.pk, 'version_no': '2.1',
        })
        version.refresh_from_db()
        self.assertEqual(version.version_no, '2.0')


class TimelineTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.cycle = NeedsSurveyCycle.objects.create(name='حصر السجل', target_year=2026)
        unit = OrgUnit.objects.create(code='U-01', name='وحدة السجل', path='U-01')
        cls.unit = unit
        cls.survey_req = NeedsSurveyRequest.objects.create(
            cycle=cls.cycle, title='طلب السجل',
            approver_org_unit_code=unit.code, approver_org_unit_name=unit.name,
        )
        cls.survey_unit = cls.cycle.units.create(
            request=cls.survey_req,
            org_unit_code=unit.code, org_unit_name=unit.name,
        )
        cls.need = TrainingNeed.objects.create(
            cycle=cls.cycle, org_unit_code=unit.code, org_unit_name=unit.name,
            title='احتياج السجل', status=Statuses.NEED_SENT,
        )
        cls.owner = make_user('need_owner', make_role('NeedOwner', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_ENTER,
        ], scope=Role.SCOPE_ORG))
        cls.owner.org_unit = unit
        cls.owner.save(update_fields=['org_unit'])
        cls.outsider = make_user('timeline_outsider', make_role('TimelineOutsider', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_ENTER,
        ], scope=Role.SCOPE_ORG))

    def test_need_timeline_shows_lifecycle(self):
        AuditLog.objects.create(
            actor=self.owner, username=self.owner.username,
            action='Create', module='training',
            entity='TrainingNeed', entity_id=str(self.need.pk),
            details='إنشاء السجل',
        )
        self.client.force_login(self.owner)
        response = self.client.get(reverse('training:timeline', args=['need', self.need.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'سجل الاحتياج')
        self.assertContains(response, 'إنشاء الاحتياج')

    def test_need_timeline_derives_creation_when_audit_missing(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse('training:timeline', args=['need', self.need.pk]))
        self.assertContains(response, 'إنشاء الاحتياج')

    def test_need_timeline_includes_submission_and_org_approval(self):
        now = timezone.now()
        self.survey_req.status = 'Approved'
        self.survey_req.submitted_at = now - timedelta(days=1)
        self.survey_req.reviewed_at = now
        self.survey_req.reviewed_by = self.owner.username
        self.survey_req.save(update_fields=[
            'status', 'submitted_at', 'reviewed_at', 'reviewed_by',
        ])
        self.need.status = Statuses.NEED_PENDING_REVIEW
        self.need.submitted_at = now - timedelta(days=2)
        self.need.submitted_by = self.owner.username
        self.need.save(update_fields=['status', 'submitted_at', 'submitted_by'])
        self.client.force_login(self.owner)
        response = self.client.get(reverse('training:timeline', args=['need', self.need.pk]))
        self.assertContains(response, 'إرسال الاحتياج للمراجعة')
        self.assertContains(response, 'اعتماد طلب الحصر وإحالة الاحتياج للمراجعة')

    def test_need_timeline_derives_review_when_audit_missing(self):
        self.need.status = Statuses.APPROVED
        self.need.reviewed_at = timezone.now()
        self.need.reviewed_by = 'مراجع التدريب'
        self.need.review_reason = 'مطابق لاحتياج الخطة'
        self.need.save(update_fields=[
            'status', 'reviewed_at', 'reviewed_by', 'review_reason',
        ])
        self.client.force_login(self.owner)
        response = self.client.get(reverse('training:timeline', args=['need', self.need.pk]))
        self.assertContains(response, 'اعتماد الاحتياج')
        self.assertContains(response, 'مطابق لاحتياج الخطة')

    def test_need_timeline_does_not_duplicate_review_audit(self):
        self.need.status = Statuses.APPROVED
        self.need.reviewed_at = timezone.now()
        self.need.save(update_fields=['status', 'reviewed_at'])
        AuditLog.objects.create(
            actor=self.owner, username=self.owner.username,
            action='NeedApprove', module='training',
            entity='TrainingNeed', entity_id=str(self.need.pk),
            details='تم الاعتماد من سجل التدقيق',
        )
        self.client.force_login(self.owner)
        response = self.client.get(reverse('training:timeline', args=['need', self.need.pk]))
        self.assertContains(response, 'الاحتياج: اعتماد')
        self.assertNotContains(response, 'اعتماد الاحتياج')

    def test_unit_timeline_requires_scope(self):
        self.client.force_login(self.outsider)
        response = self.client.get(reverse('training:timeline', args=['unit', self.survey_unit.pk]))
        self.assertEqual(response.status_code, 403)

    def test_unknown_timeline_kind_is_denied(self):
        self.client.force_login(self.owner)
        self.assertEqual(
            self.client.get(reverse('training:timeline', args=['unknown', 1])).status_code, 403)


class SurveyDetailActionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.cycle = NeedsSurveyCycle.objects.create(
            name='حصر الإجراءات', target_year=2026, status=Statuses.OPEN,
            start_date='2026-01-01', end_date='2026-12-31',
        )
        cls.approver = OrgUnit.objects.create(
            code='APR', name='إدارة الاعتماد', manager_file_number='APR-MGR')
        cls.approver_head = make_user('survey_approver_head', make_role('ApproverHead', [
            Caps.PORTAL, Caps.TRAINING_VIEW,
        ]))
        cls.approver_head.org_unit = cls.approver
        cls.approver_head.employee_file_number = 'APR-MGR'
        cls.approver_head.save(update_fields=['org_unit', 'employee_file_number'])
        cls.target_org = OrgUnit.objects.create(
            code='TARGET', name='الوحدة المستهدفة', manager_file_number='TARGET-MGR')
        cls.target_manager = make_user('survey_target_manager', None)
        cls.target_manager.org_unit = cls.target_org
        cls.target_manager.employee_file_number = 'TARGET-MGR'
        cls.target_manager.save(update_fields=['org_unit', 'employee_file_number'])
        cls.reviewer = make_user('survey_reviewer', make_role('SurveyReviewer', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_REVIEW,
        ]))
        cls.backup_reviewer = make_user('survey_backup_reviewer', make_role('SurveyBackupReviewer', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_REVIEW,
        ]))
        cls.backup_reviewer.employee_file_number = 'BACKUP-1'
        cls.backup_reviewer.save(update_fields=['employee_file_number'])
        cls.enterer = make_user('survey_enterer', make_role('SurveyEnterer', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_NEEDS_ENTER,
        ], scope=Role.SCOPE_ORG))
        cls.survey_request = NeedsSurveyRequest.objects.create(
            cycle=cls.cycle, title='طلب الإجراءات',
            approver_org_unit_code=cls.approver.code,
            approver_org_unit_name=cls.approver.name,
        )
        cls.unit_a = cls.cycle.units.create(
            request=cls.survey_request, org_unit_code='A-1', org_unit_name='وحدة ألف')
        cls.unit_b = cls.cycle.units.create(
            request=cls.survey_request, org_unit_code='B-1', org_unit_name='وحدة باء')
        cls.unit_a_need = TrainingNeed.objects.create(
            cycle=cls.cycle, org_unit_code=cls.unit_a.org_unit_code,
            org_unit_name=cls.unit_a.org_unit_name, title='احتياج ألف الأساسي',
            status=Statuses.NEED_SENT, submitted_at=timezone.now())
        cls.unit_b_need = TrainingNeed.objects.create(
            cycle=cls.cycle, org_unit_code=cls.unit_b.org_unit_code,
            org_unit_name=cls.unit_b.org_unit_name, title='احتياج باء الأساسي',
            status=Statuses.NEED_SENT, submitted_at=timezone.now())
        cls.category = TrainingCategory.objects.create(name='تصنيف الحصر')

    def url(self):
        return reverse('training:survey_detail', args=[self.cycle.pk])

    def _actions_by_unit(self, response):
        return {row['obj'].pk: [action['label'] for action in row['actions']]
                for row in response.context['table_rows']}

    def _cell_value(self, row, key):
        return next(cell['value'] for cell in row['cells'] if cell['key'] == key)

    def _need_payload(self, unit, title, action='submit'):
        return {
            'survey_unit': unit.pk, 'title': title, 'source': 'Management',
            'category': self.category.pk, 'skill_description': 'مهارة احتياج الاختبار',
            'priority': 'Medium', 'target_count': 2, 'action': action,
        }

    def _add_pending_request(self, title='طلب معلق للاختبار'):
        self.client.force_login(self.reviewer)
        self.client.post(self.url(), {
            'action': 'add-request', 'req_title': title,
            'req_units': json.dumps([self.target_org.code]),
            'req_approver': self.approver.code, 'req_sub': 'on',
        })
        return self.cycle.requests.get(title=title)

    def test_only_request_owns_the_workflow_status(self):
        self.assertIn('status', {field.name for field in NeedsSurveyRequest._meta.fields})
        self.assertNotIn('status', {field.name for field in NeedsSurveyUnit._meta.fields})
        self.assertEqual(NeedsSurveyRequest._meta.get_field('status').default, 'Pending')

    def test_request_code_is_generated_and_filterable(self):
        self.assertEqual(self.survey_request.code, f'REQ-{self.survey_request.pk:05d}')
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url(), {'f_request__code': self.survey_request.code})
        self.assertEqual({row['obj'].pk for row in response.context['table_rows']},
                         {self.unit_a.pk, self.unit_b.pk})

    def test_survey_table_is_simplified_and_uses_one_actions_dropdown(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        columns = [column['key'] for column in response.context['table_columns']]
        self.assertEqual(columns, [
            'request__code', 'org_unit_name', 'request__approver_org_unit_name',
            'assignee_username', 'need_summary', 'status', 'actions',
        ])
        self.assertTrue(response.context['table_actions_dropdown'])
        self.assertNotIn('action_requests', response.context)
        content = response.content.decode()
        self.assertEqual(content.count('<details class="actions-menu" name="table-row-actions">'), 2)
        self.assertIn('name="survey-cycle-actions"', content)
        self.assertNotIn('name="survey-request-actions"', content)
        self.assertNotIn('value="submit-unit"', content)
        self.assertNotIn('value="submit-request"', content)
        self.assertNotIn('survey-request-queue', content)
        for obsolete in (
            'الحالة المدمجة', 'الخطوة التالية', 'الوحدة مكتملة',
            'جاهز للإرسال', 'survey-focus-filters', 'حالة الطلب موحدة',
            'الوحدات المستهدفة', 'registration-summary-fields',
        ):
            self.assertNotIn(obsolete, content)
        self.assertContains(response, 'نطاق الحصر')
        self.assertContains(response, 'تشمل')
        self.assertContains(response, '<h3>طلبات الحصر والوحدات</h3>', html=True)
        for row in response.context['table_rows']:
            cells = {cell['key']: cell for cell in row['cells']}
            self.assertEqual(cells['org_unit_name']['sub'], '')
            self.assertEqual(cells['request__code']['sub'], '')
            self.assertEqual(cells['request__code']['value'], self.survey_request.code)

    def test_need_summary_shows_all_decision_fields_and_aggregates_needs(self):
        category = TrainingCategory.objects.create(name='تحليل البيانات')
        program = TrainingProgram.objects.create(name='Python', category=category)
        self.unit_a_need.skill_description = 'تحليل مؤشرات الأداء'
        self.unit_a_need.save(update_fields=['skill_description'])
        TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.unit_a.org_unit_code,
            org_unit_name=self.unit_a.org_unit_name, title='عنوان لا ينبغي أن يظهر في الملخص',
            category=category, proposed_program=program,
            priority='Low', final_priority='High', target_count=7, status=Statuses.DRAFT,
        )
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        row = next(row for row in response.context['table_rows']
                   if row['obj'].pk == self.unit_a.pk)
        summary = next(cell for cell in row['cells'] if cell['key'] == 'need_summary')
        self.assertEqual(summary['value'], 'يحتاج استكمالًا')
        self.assertEqual(summary['tone'], 'warn')
        self.assertEqual(summary['raw'], '')
        self.assertEqual(
            str(summary['sub']),
            'المهارة: تحليل مؤشرات الأداء · التصنيف: تحليل البيانات · البرنامج: Python'
            '<br>إجمالي العدد المستهدف: 8 · أعلى أولوية: مرتفعة',
        )
        self.assertEqual(summary['url'],
                         f"{reverse('training:survey_needs_table', args=[self.cycle.pk])}?unit={self.unit_a.pk}")
        self.assertContains(response, '<span class="badge warn">يحتاج استكمالًا</span>')
        self.assertContains(
            response,
            '<span class="cell-sub">المهارة: تحليل مؤشرات الأداء · '
            'التصنيف: تحليل البيانات · البرنامج: Python'
            '<br>إجمالي العدد المستهدف: 8 · أعلى أولوية: مرتفعة</span>',
        )
        self.assertNotContains(response, 'عنوان لا ينبغي أن يظهر في الملخص')

    def test_registration_summary_is_complete_in_exports(self):
        category = TrainingCategory.objects.create(name='تحليل البيانات')
        program = TrainingProgram.objects.create(name='Python', category=category)
        self.unit_a_need.skill_description = 'تحليل الأداء'
        self.unit_a_need.save(update_fields=['skill_description'])
        TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.unit_a.org_unit_code,
            org_unit_name=self.unit_a.org_unit_name, title='عنوان لا يُصدّر في الملخص',
            skill_description='تحليل مؤشرات الأداء', category=category,
            proposed_program=program, priority='Low', final_priority='High',
            target_count=7, status=Statuses.DRAFT,
        )
        not_started = self.cycle.units.create(
            request=self.survey_request, org_unit_code='C-1', org_unit_name='وحدة لم تبدأ')
        no_needs = self.cycle.units.create(
            request=self.survey_request, org_unit_code='D-1', org_unit_name='وحدة بلا احتياجات',
            no_needs=True)
        expected = {
            self.unit_a.org_unit_name: '\n'.join([
                'يحتاج استكمالًا',
                'المهارة: تحليل مؤشرات الأداء · تحليل الأداء',
                'التصنيف: تحليل البيانات',
                'البرنامج: Python',
                'إجمالي العدد المستهدف: 8',
                'أعلى أولوية: مرتفعة',
            ]),
            self.unit_b.org_unit_name: '\n'.join([
                'التسجيل مكتمل',
                'المهارة: لم تُحدد المهارة',
                'التصنيف: —',
                'البرنامج: —',
                'العدد المستهدف: 1',
                'الأولوية: متوسطة',
            ]),
            not_started.org_unit_name: 'لم يبدأ التسجيل',
            no_needs.org_unit_name: 'لا توجد احتياجات',
        }
        self.client.force_login(self.reviewer)

        response = self.client.get(self.url(), {'export': 'csv'})
        self.assertEqual(response.status_code, 200)
        rows = list(csv.DictReader(StringIO(response.content.decode('utf-8-sig'))))
        summaries = {row['الوحدة']: row['ملخص التسجيل'] for row in rows}
        self.assertEqual(summaries, expected)
        self.assertNotIn('عنوان لا يُصدّر في الملخص', response.content.decode('utf-8-sig'))

        response = self.client.get(self.url(), {'export': 'xlsx'})
        self.assertEqual(response.status_code, 200)
        sheet = load_workbook(BytesIO(response.content), read_only=True).active
        xlsx_rows = list(sheet.iter_rows(values_only=True))
        xlsx_headers = xlsx_rows[0]
        xlsx_summaries = {
            row[xlsx_headers.index('الوحدة')]: row[xlsx_headers.index('ملخص التسجيل')]
            for row in xlsx_rows[1:]
        }
        self.assertEqual(xlsx_summaries, expected)

        with patch('core.table.pdf_response', return_value=HttpResponse('pdf')) as pdf_response:
            response = self.client.get(self.url(), {'export': 'pdf'})
        self.assertEqual(response.status_code, 200)
        table = pdf_response.call_args.kwargs['sections'][0]['table']
        pdf_summaries = {
            row[table['headers'].index('الوحدة')]: row[table['headers'].index('ملخص التسجيل')]
            for row in table['rows']
        }
        self.assertEqual(pdf_summaries, expected)

        response = self.client.get(self.url(), {'export': 'pdf'})
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_complete_not_started_and_empty_units_have_distinct_status_badges(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        rows = {row['obj'].pk: row for row in response.context['table_rows']}
        complete = next(cell for cell in rows[self.unit_a.pk]['cells']
                        if cell['key'] == 'need_summary')
        self.assertEqual(complete['value'], 'التسجيل مكتمل')
        self.assertEqual(complete['tone'], 'ok')
        self.assertEqual(complete['raw'], '')
        self.assertEqual(
            str(complete['sub']),
            'المهارة: لم تُحدد المهارة · التصنيف: — · البرنامج: —'
            '<br>العدد المستهدف: 1 · الأولوية: متوسطة',
        )
        self.assertContains(response, '<span class="badge ok">التسجيل مكتمل</span>')
        self.assertNotContains(response, 'احتياج ألف الأساسي')
        self.unit_b_need.delete()
        response = self.client.get(self.url())
        rows = {row['obj'].pk: row for row in response.context['table_rows']}
        not_started = next(cell for cell in rows[self.unit_b.pk]['cells']
                           if cell['key'] == 'need_summary')
        self.assertEqual(not_started['value'], 'لم يبدأ التسجيل')
        self.assertEqual(not_started['tone'], 'muted')
        self.assertEqual(not_started['sub'], '')
        self.assertEqual(not_started['raw'], '')
        self.assertContains(response, '<span class="badge muted">لم يبدأ التسجيل</span>')
        self.unit_b.no_needs = True
        self.unit_b.save(update_fields=['no_needs'])
        response = self.client.get(self.url())
        rows = {row['obj'].pk: row for row in response.context['table_rows']}
        empty = next(cell for cell in rows[self.unit_b.pk]['cells']
                     if cell['key'] == 'need_summary')
        self.assertEqual(empty['value'], 'لا توجد احتياجات')
        self.assertEqual(empty['tone'], 'muted')
        self.assertEqual(empty['sub'], '')
        self.assertEqual(empty['raw'], '')
        self.assertContains(response, '<span class="badge muted">لا توجد احتياجات</span>')

    def test_survey_breadcrumbs_keep_full_chain_and_immediate_parent(self):
        detail_url = self.url()
        self.client.force_login(self.reviewer)
        response = self.client.get(detail_url)
        self.assertEqual(
            [crumb['label'] for crumb in response.context['breadcrumbs']][-2:],
            ['عمليات حصر الاحتياجات', self.cycle.name],
        )
        self.assertEqual(
            response.context['breadcrumb_back']['url'], reverse('training:needs_surveys'))

        response = self.client.get(reverse('training:survey_edit', args=[self.cycle.pk]))
        self.assertEqual(
            [crumb['label'] for crumb in response.context['breadcrumbs']][-3:],
            ['عمليات حصر الاحتياجات', self.cycle.name, 'إدارة عملية الحصر'],
        )
        self.assertEqual(response.context['breadcrumb_back']['url'], detail_url)

    def test_rows_without_detail_urls_do_not_trigger_navigation(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        self.assertTrue(all(row['url'] == '' for row in response.context['table_rows']))
        self.assertNotContains(response, 'data-row-url=')

    def test_request_review_actions_are_in_unit_rows_without_manual_submission(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        self.assertEqual([row['request'].pk for row in response.context['requests']],
                         [self.survey_request.pk])
        for unit_actions in self._actions_by_unit(response).values():
            self.assertNotIn('إرسال الطلب للاعتماد', unit_actions)
            self.assertNotIn('اعتماد الطلب', unit_actions)
            self.assertNotIn('إرجاع الطلب', unit_actions)

        self.survey_request.status = 'Submitted'
        self.survey_request.save(update_fields=['status'])
        self.client.force_login(self.approver_head)
        response = self.client.get(self.url())
        for unit_actions in self._actions_by_unit(response).values():
            self.assertIn('اعتماد الطلب', unit_actions)
            self.assertIn('إرجاع الطلب', unit_actions)
            self.assertNotIn('إرسال الطلب للاعتماد', unit_actions)
        self.assertEqual(response.content.decode().count('value="approve-request"'), 2)
        self.assertNotContains(response, 'value="submit-request"')

    def test_request_actions_survive_filtering_first_unit(self):
        self.survey_request.status = 'Submitted'
        self.survey_request.save(update_fields=['status'])
        self.client.force_login(self.approver_head)
        response = self.client.get(self.url(), {'q': 'باء'})
        actions = self._actions_by_unit(response)
        self.assertEqual(list(actions), [self.unit_b.pk])
        self.assertIn('اعتماد الطلب', actions[self.unit_b.pk])
        self.assertIn('إرجاع الطلب', actions[self.unit_b.pk])
        self.assertContains(response, 'value="approve-request"')
        self.assertNotContains(response, 'value="submit-request"')

    def test_approved_request_has_no_review_or_submit_action(self):
        self.survey_request.status = 'Approved'
        self.survey_request.save(update_fields=['status'])
        self.client.force_login(self.approver_head)
        response = self.client.get(self.url())
        self.assertNotContains(response, 'value="submit-request"')
        self.assertNotContains(response, 'value="approve-request"')
        for row in response.context['table_rows']:
            self.assertEqual(self._cell_value(row, 'status'), 'معتمد من الجهة')
            actions = [action['label'] for action in row['actions']]
            self.assertNotIn('اعتماد الطلب', actions)
            self.assertNotIn('إرجاع الطلب', actions)

    def test_approved_request_without_assignee_does_not_show_unassigned(self):
        self.survey_request.status = 'Approved'
        self.survey_request.save(update_fields=['status'])
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        for row in response.context['table_rows']:
            self.assertEqual(self._cell_value(row, 'assignee_username'), '—')
        self.assertNotContains(response, 'لم يُسند')

    def test_pending_request_without_assignee_shows_unassigned(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        for row in response.context['table_rows']:
            self.assertEqual(self._cell_value(row, 'assignee_username'), 'لم يُسند')

    def test_pending_request_with_started_units_shows_registration_progress(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        for row in response.context['table_rows']:
            self.assertEqual(self._cell_value(row, 'status'), 'قيد التسجيل')
        self.assertNotContains(response, 'مسودة الطلب')
        self.assertNotContains(response, 'value="submit-request"')

    def test_pending_request_without_activity_shows_not_started(self):
        self.survey_request.units.all().delete()
        new_unit = self.cycle.units.create(
            request=self.survey_request, org_unit_code='C-1', org_unit_name='وحدة لم تبدأ')
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        row = next(row for row in response.context['table_rows'] if row['obj'].pk == new_unit.pk)
        self.assertEqual(self._cell_value(row, 'status'), 'لم يبدأ التسجيل')
        self.assertNotContains(response, 'مسودة الطلب')

    def test_request_readiness_rejects_incomplete_need_statuses(self):
        from .views.needs import request_is_ready

        for status in (Statuses.DRAFT, Statuses.NEED_RETURNED, Statuses.NEED_INQUIRY):
            with self.subTest(status=status):
                self.unit_a_need.status = status
                self.unit_a_need.save(update_fields=['status'])
                self.assertFalse(request_is_ready(self.survey_request))
                self.unit_a_need.status = Statuses.NEED_SENT
                self.unit_a_need.save(update_fields=['status'])
        self.assertTrue(request_is_ready(self.survey_request))

    def test_no_needs_unit_is_ready_only_without_needs(self):
        from .views.needs import request_is_ready

        self.unit_b_need.delete()
        self.assertFalse(request_is_ready(self.survey_request))
        self.unit_b.no_needs = True
        self.unit_b.save(update_fields=['no_needs'])
        self.assertTrue(request_is_ready(self.survey_request))

    def test_returned_request_has_no_manual_resubmit_action(self):
        self.survey_request.status = 'Returned'
        self.survey_request.save(update_fields=['status'])
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        for row in response.context['table_rows']:
            self.assertEqual(self._cell_value(row, 'status'), 'معاد للاستكمال')
            actions = [action['label'] for action in row['actions']]
            self.assertNotIn('إعادة إرسال الطلب', actions)
            self.assertNotIn('اعتماد الطلب', actions)
        self.assertNotContains(response, 'value="submit-request"')

    def test_submitted_request_status_overrides_unit_progress(self):
        self.survey_request.status = 'Submitted'
        self.survey_request.save(update_fields=['status'])
        self.client.force_login(self.approver_head)
        response = self.client.get(self.url())
        for row in response.context['table_rows']:
            self.assertEqual(self._cell_value(row, 'status'), 'لدى الجهة للاعتماد')
            actions = [action['label'] for action in row['actions']]
            self.assertIn('اعتماد الطلب', actions)
            self.assertIn('إرجاع الطلب', actions)

    def test_assignee_cannot_manage_assignment_or_delegations(self):
        self.unit_a.assignee_username = self.enterer.username
        self.unit_a.save(update_fields=['assignee_username'])
        self.client.force_login(self.enterer)
        response = self.client.get(self.url())
        actions = self._actions_by_unit(response)[self.unit_a.pk]
        self.assertNotIn('تعيين المسؤول', actions)
        self.assertNotIn('التفويضات', actions)
        self.assertEqual(self.client.post(self.url(), {
            'action': 'assign-unit', 'unit': self.unit_a.pk,
            'assignee_file_number': self.target_manager.employee_file_number,
        }).status_code, 403)
        self.assertEqual(self.client.post(self.url(), {
            'action': 'add-delegate', 'unit': self.unit_a.pk,
            'delegate_file_number': self.backup_reviewer.employee_file_number,
        }).status_code, 403)
        self.unit_a.refresh_from_db()
        self.assertEqual(self.unit_a.assignee_username, self.enterer.username)
        self.assertFalse(self.unit_a.delegations.exists())

    def test_unit_manager_can_manage_assignment_and_delegations(self):
        self.enterer.employee_file_number = 'ENT-1'
        self.enterer.save(update_fields=['employee_file_number'])
        self.unit_a.manager_file_number = self.target_manager.employee_file_number
        self.unit_a.save(update_fields=['manager_file_number'])
        self.client.force_login(self.target_manager)
        response = self.client.get(self.url())
        actions = self._actions_by_unit(response)[self.unit_a.pk]
        self.assertIn('تعيين المسؤول', actions)
        self.assertIn('التفويضات', actions)
        self.assertContains(response, 'name="delegate_file_number"')
        self.assertContains(response, 'name="delegate_name"')
        self.assertNotContains(response, 'name="delegate_username"')
        response = self.client.post(self.url(), {
            'action': 'assign-unit', 'unit': self.unit_a.pk,
            'assignee_file_number': self.enterer.employee_file_number,
        })
        self.assertEqual(response.status_code, 302)
        self.unit_a.refresh_from_db()
        self.assertEqual(self.unit_a.assignee_username, self.enterer.username)
        self.client.post(self.url(), {
            'action': 'add-delegate', 'unit': self.unit_a.pk,
            'delegate_file_number': self.backup_reviewer.employee_file_number,
        })
        self.assertTrue(self.unit_a.delegations.filter(username=self.backup_reviewer.username).exists())

    def test_delegation_requires_an_active_user_file_number(self):
        self.unit_a.manager_file_number = self.target_manager.employee_file_number
        self.unit_a.save(update_fields=['manager_file_number'])
        self.client.force_login(self.target_manager)
        for file_number in ('', 'UNKNOWN-FILE'):
            with self.subTest(file_number=file_number):
                response = self.client.post(self.url(), {
                    'action': 'add-delegate', 'unit': self.unit_a.pk,
                    'delegate_file_number': file_number,
                })
                self.assertRedirects(response, self.url())
                self.assertFalse(self.unit_a.delegations.exists())

        self.backup_reviewer.is_active = False
        self.backup_reviewer.save(update_fields=['is_active'])
        response = self.client.post(self.url(), {
            'action': 'add-delegate', 'unit': self.unit_a.pk,
            'delegate_file_number': self.backup_reviewer.employee_file_number,
        })
        self.assertRedirects(response, self.url())
        self.assertFalse(self.unit_a.delegations.exists())

    def test_unit_need_counts_and_cycle_total_remain_available(self):
        for title in ('احتياج ألف 1', 'احتياج ألف 2'):
            TrainingNeed.objects.create(
                cycle=self.cycle, org_unit_code=self.unit_a.org_unit_code,
                org_unit_name=self.unit_a.org_unit_name, title=title)
        TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.unit_b.org_unit_code,
            org_unit_name=self.unit_b.org_unit_name, title='احتياج باء')
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        counts = {row['obj'].pk: row['obj'].needs_count
                  for row in response.context['table_rows']}
        self.assertEqual(counts, {self.unit_a.pk: 3, self.unit_b.pk: 2})
        self.assertEqual(response.context['needs_count'], 5)
        self.assertNotIn('needs', response.context)

    def test_standard_status_filter_works_and_legacy_focus_is_ignored(self):
        self.survey_request.status = 'Submitted'
        self.survey_request.save(update_fields=['status'])
        other_request = self.cycle.requests.create(
            title='طلب يحتاج إجراء', approver_org_unit_code=self.approver.code,
            approver_org_unit_name=self.approver.name)
        other_unit = self.cycle.units.create(
            request=other_request, org_unit_code='C-1', org_unit_name='وحدة جيم')
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url(), {'f_status': 'Submitted'})
        self.assertEqual({row['obj'].pk for row in response.context['table_rows']},
                         {self.unit_a.pk, self.unit_b.pk})
        response = self.client.get(self.url(), {'f_status': 'Pending'})
        self.assertEqual([row['obj'].pk for row in response.context['table_rows']],
                         [other_unit.pk])
        response = self.client.get(self.url(), {'focus': 'approval'})
        self.assertEqual({row['obj'].pk for row in response.context['table_rows']},
                         {self.unit_a.pk, self.unit_b.pk, other_unit.pk})

    def test_survey_detail_shows_requests_only_without_needs_tabs(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url(), {
            'tab': 'needs', 'unit': self.unit_a.pk,
        })
        self.assertNotIn('active_tab', response.context)
        self.assertNotIn('need_embed_query', response.context)
        content = response.content.decode()
        self.assertContains(response, 'class="ana-card-head"')
        self.assertContains(response, 'survey-table-body')
        self.assertNotIn('tab-panel-head', content)
        for obsolete in ('data-tabs', 'data-tab-pane', 'data-embed', 'data-lazy'):
            self.assertNotIn(obsolete, content, obsolete)

    def test_request_and_unit_cells_link_to_needs_drilldown(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        row = response.context['table_rows'][0]
        urls = {cell['key']: cell['url'] for cell in row['cells']}
        needs_url = reverse('training:survey_needs_table', args=[self.cycle.pk])
        self.assertEqual(urls['org_unit_name'], f'{needs_url}?unit={self.unit_a.pk}')
        self.assertEqual(urls['request__code'], f'{needs_url}?request={self.survey_request.pk}')
        self.assertEqual(urls['need_summary'], f'{needs_url}?unit={self.unit_a.pk}')

    def test_assignment_forms_render_only_for_current_page(self):
        for index in range(9):
            self.cycle.units.create(
                request=self.survey_request, org_unit_code=f'PAGE-{index}',
                org_unit_name=f'وحدة صفحة {index}')
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url(), {'size': '10'})
        self.assertEqual(len(response.context['object_list']), 10)
        self.assertEqual(response.content.decode().count('data-modal="assign-'), 10)
        self.assertEqual(response.content.decode().count('data-modal="delegate-'), 10)

    def test_needs_detail_sort_preserves_unit_context_and_page_navigation(self):
        need_a = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.unit_a.org_unit_code,
            org_unit_name=self.unit_a.org_unit_name, title='احتياج ألف',
        )
        TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.unit_b.org_unit_code,
            org_unit_name=self.unit_b.org_unit_name, title='احتياج باء',
        )
        self.client.force_login(self.reviewer)
        response = self.client.get(
            reverse('training:survey_needs_table', args=[self.cycle.pk]),
            {'unit': self.unit_a.pk, 'sort': 'title', 'dir': 'asc'},
        )
        self.assertTemplateUsed(response, 'training/list_base.html')
        self.assertEqual(list(response.context['object_list']), [need_a, self.unit_a_need])
        self.assertEqual(response.context['page_title'], 'الاحتياجات المسجلة')
        self.assertEqual(response.context['back_url'],
                         f'{self.url()}?unit={self.unit_a.pk}')
        self.assertContains(response, self.unit_a.org_unit_name)

    def test_unit_manager_can_open_only_their_scoped_needs_detail(self):
        self.unit_a.manager_file_number = self.target_manager.employee_file_number
        self.unit_a.save(update_fields=['manager_file_number'])
        self.client.force_login(self.target_manager)
        response = self.client.get(
            reverse('training:survey_needs_table', args=[self.cycle.pk]),
            {'unit': self.unit_a.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['object_list']), [self.unit_a_need])

    def test_approver_can_open_all_needs_for_the_request(self):
        self.client.force_login(self.approver_head)
        response = self.client.get(
            reverse('training:survey_needs_table', args=[self.cycle.pk]),
            {'request': self.survey_request.pk},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.context['object_list']),
                         {self.unit_a_need, self.unit_b_need})
        self.assertEqual(response.context['back_url'],
                         f'{self.url()}?request={self.survey_request.pk}')

    def test_legacy_unit_submission_action_is_rejected(self):
        self.client.force_login(self.reviewer)
        response = self.client.post(self.url(), {
            'action': 'submit-unit', 'unit': self.unit_a.pk,
        })
        self.assertEqual(response.status_code, 403)
        self.survey_request.refresh_from_db()
        self.assertEqual(self.survey_request.status, 'Pending')

    def test_manual_request_submission_is_rejected(self):
        for user in (self.enterer, self.reviewer):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.post(self.url(), {
                    'action': 'submit-request', 'req': self.survey_request.pk,
                })
                self.assertEqual(response.status_code, 403)
                self.survey_request.refresh_from_db()
                self.assertEqual(self.survey_request.status, 'Pending')

    def test_saving_need_as_draft_does_not_submit_request(self):
        self.unit_a.assignee_username = self.enterer.username
        self.unit_a.save(update_fields=['assignee_username'])
        self.client.force_login(self.enterer)
        response = self.client.post(
            reverse('training:need_create'),
            self._need_payload(self.unit_a, 'احتياج محفوظ كمسودة', action='save'),
        )
        self.assertEqual(response.status_code, 302)
        need = TrainingNeed.objects.get(title='احتياج محفوظ كمسودة')
        self.assertEqual(need.status, Statuses.DRAFT)
        self.assertIsNone(need.submitted_at)
        self.survey_request.refresh_from_db()
        self.assertEqual(self.survey_request.status, 'Pending')
        self.assertFalse(AuditLog.objects.filter(
            entity='NeedsSurveyRequest', entity_id=str(self.survey_request.pk),
            action='SurveyRequestSubmitted',
        ).exists())
        self.assertFalse(Notification.objects.filter(
            subject_type='NeedsSurveyRequest', subject_id=str(self.survey_request.pk),
            required_action='مراجعة طلب الحصر واعتماده',
        ).exists())

    def test_final_need_submission_automatically_submits_ready_request(self):
        self.survey_request.units.update(assignee_username=self.enterer.username)
        self.unit_a_need.status = Statuses.DRAFT
        self.unit_a_need.draft_owner_username = self.enterer.username
        self.unit_a_need.submitted_at = None
        self.unit_a_need.save(update_fields=[
            'status', 'draft_owner_username', 'submitted_at',
        ])
        self.client.force_login(self.enterer)
        response = self.client.post(
            reverse('training:need_edit', args=[self.unit_a_need.pk]),
            self._need_payload(self.unit_a, 'احتياج ألف النهائي'),
        )
        self.assertEqual(response.status_code, 302)
        self.unit_a_need.refresh_from_db()
        self.survey_request.refresh_from_db()
        self.assertEqual(self.unit_a_need.status, Statuses.NEED_SENT)
        self.assertEqual(self.unit_a_need.submitted_by, self.enterer.username)
        self.assertIsNotNone(self.unit_a_need.submitted_at)
        self.assertEqual(self.survey_request.status, 'Submitted')
        self.assertEqual(self.survey_request.submitted_by, self.enterer.username)
        self.assertIsNotNone(self.survey_request.submitted_at)
        self.assertTrue(AuditLog.objects.filter(
            entity='NeedsSurveyRequest', entity_id=str(self.survey_request.pk),
            action='SurveyRequestSubmitted',
        ).exists())
        self.assertTrue(Notification.objects.filter(
            user=self.approver_head, subject_type='NeedsSurveyRequest',
            subject_id=str(self.survey_request.pk), required_action='مراجعة طلب الحصر واعتماده',
        ).exists())

    def test_submission_notifies_global_reviewer_when_approver_has_no_account(self):
        self.approver.manager_file_number = ''
        self.approver.save(update_fields=['manager_file_number'])
        self.unit_a.assignee_username = self.enterer.username
        self.unit_a.save(update_fields=['assignee_username'])
        self.client.force_login(self.enterer)
        response = self.client.post(
            reverse('training:need_create'),
            self._need_payload(self.unit_a, 'احتياج يشغّل الإرسال التلقائي'),
        )
        self.assertEqual(response.status_code, 302)
        self.survey_request.refresh_from_db()
        self.assertEqual(self.survey_request.status, 'Submitted')
        self.assertTrue(Notification.objects.filter(
            user=self.backup_reviewer, subject_type='NeedsSurveyRequest',
            subject_id=str(self.survey_request.pk), required_action='مراجعة طلب الحصر واعتماده',
        ).exists())

    def test_approving_request_refers_its_sent_needs_to_training_review(self):
        self.unit_a.org_unit_code = self.target_org.code
        self.unit_a.org_unit_name = self.target_org.name
        self.unit_a.manager_file_number = self.target_org.manager_file_number
        self.unit_a.manager_name = 'مدير الوحدة'
        self.unit_a.save(update_fields=[
            'org_unit_code', 'org_unit_name', 'manager_file_number', 'manager_name'])
        submitted_at = timezone.now()
        NeedsSurveyDelegation.objects.create(
            survey_unit=self.unit_a, username=self.enterer.username,
            full_name=self.enterer.display_name, created_by=self.reviewer.username)
        self.survey_request.status = 'Submitted'
        self.survey_request.submitted_at = submitted_at
        self.survey_request.save(update_fields=['status', 'submitted_at'])
        need = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.target_org.code,
            org_unit_name=self.target_org.name,
            title='احتياج مرسل', status=Statuses.NEED_SENT,
            submitted_at=submitted_at, submitted_by=self.enterer.username,
        )
        late_need = TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.target_org.code,
            org_unit_name=self.target_org.name,
            title='احتياج لاحق للقطة', status=Statuses.NEED_SENT,
            submitted_at=timezone.now(),
        )
        self.client.force_login(self.approver_head)
        response = self.client.post(self.url(), {
            'action': 'approve-request', 'req': self.survey_request.pk, 'note': 'معتمد',
        })
        self.assertEqual(response.status_code, 302)
        self.survey_request.refresh_from_db()
        need.refresh_from_db()
        late_need.refresh_from_db()
        self.assertEqual(self.survey_request.status, 'Approved')
        self.assertEqual(self.survey_request.reviewed_by, self.approver_head.username)
        self.assertEqual(need.status, Statuses.NEED_PENDING_REVIEW)
        self.assertEqual(need.reviewed_by, self.approver_head.username)
        self.assertEqual(late_need.status, Statuses.NEED_SENT)
        self.assertTrue(Notification.objects.filter(
            user=self.target_manager, subject_type='NeedsSurveyRequest',
            subject_id=str(self.survey_request.pk), title__startswith='اعتماد طلب حصر:',
        ).exists())
        self.assertTrue(Notification.objects.filter(
            user=self.reviewer, subject_type='TrainingNeed', subject_id=str(need.pk),
            title__startswith='مراجعة احتياج تدريبي:',
        ).exists())
        self.assertTrue(AuditLog.objects.filter(
            entity='NeedsSurveyRequest', entity_id=str(self.survey_request.pk),
            action='SurveyRequestApproved', details__contains='1 سجله مفوض',
        ).exists())

    def test_global_reviewer_cannot_replace_existing_approver_head(self):
        self.survey_request.status = 'Submitted'
        self.survey_request.submitted_at = timezone.now()
        self.survey_request.save(update_fields=['status', 'submitted_at'])
        self.client.force_login(self.reviewer)
        response = self.client.post(self.url(), {
            'action': 'approve-request', 'req': self.survey_request.pk,
        })
        self.assertEqual(response.status_code, 403)
        self.survey_request.refresh_from_db()
        self.assertEqual(self.survey_request.status, 'Submitted')

    def test_return_requires_reason(self):
        self.survey_request.status = 'Submitted'
        self.survey_request.save(update_fields=['status'])
        self.client.force_login(self.approver_head)
        response = self.client.post(self.url(), {
            'action': 'return-request', 'req': self.survey_request.pk, 'note': '',
        }, follow=True)
        self.assertContains(response, 'سبب الإرجاع مطلوب.')
        self.survey_request.refresh_from_db()
        self.assertEqual(self.survey_request.status, 'Submitted')

    def test_add_request_persists_unit_and_notifies_unit_manager(self):
        self.client.force_login(self.reviewer)
        response = self.client.post(self.url(), {
            'action': 'add-request', 'req_title': 'طلب جديد',
            'req_units': json.dumps([self.target_org.code]),
            'req_approver': self.approver.code, 'req_sub': 'on',
        })
        self.assertRedirects(response, self.url())
        req = self.cycle.requests.get(title='طلب جديد')
        unit = req.units.get()
        self.assertEqual(unit.org_unit_code, self.target_org.code)
        self.assertTrue(unit.include_sub_units)
        self.assertEqual(unit.assignee_username, '')
        self.assertTrue(AuditLog.objects.filter(
            entity='NeedsSurveyRequest', entity_id=str(req.pk),
            action='SurveyRequestCreated').exists())
        self.assertEqual(Notification.objects.filter(
            user=self.target_manager, subject_type='NeedsSurveyUnit',
            subject_id=str(unit.pk), required_action='إدخال احتياجات الوحدة',
        ).count(), 1)
        rows = self._actions_by_unit(self.client.get(self.url()))
        self.assertIn(unit.pk, rows)

    def test_pending_request_edit_updates_details_and_target_units(self):
        req = self._add_pending_request('طلب قبل التعديل')
        second_org = OrgUnit.objects.create(code='TARGET-2', name='الوحدة الثانية')
        second_approver = OrgUnit.objects.create(code='APR-2', name='إدارة اعتماد ثانية')
        self.client.post(self.url(), {
            'action': 'edit-request', 'req': req.pk, 'req_title': 'طلب بعد التعديل',
            'req_units': json.dumps([self.target_org.code, second_org.code]),
            'req_approver': second_approver.code,
        })
        req.refresh_from_db()
        self.assertEqual(req.title, 'طلب بعد التعديل')
        self.assertEqual(req.approver_org_unit_code, second_approver.code)
        self.assertEqual(req.approver_org_unit_name, second_approver.name)
        self.assertCountEqual(
            list(req.units.values_list('org_unit_code', flat=True)),
            [self.target_org.code, second_org.code],
        )
        self.assertFalse(req.units.filter(org_unit_code=second_org.code, include_sub_units=True).exists())
        self.assertTrue(AuditLog.objects.filter(
            entity='NeedsSurveyRequest', entity_id=str(req.pk), action='SurveyRequestUpdated',
        ).exists())

    def test_pending_request_actions_open_edit_modal_and_confirm_delete(self):
        req = self._add_pending_request()
        unit = req.units.get()
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        actions = self._actions_by_unit(response)[unit.pk]
        self.assertIn('تعديل الطلب', actions)
        self.assertIn('حذف الطلب', actions)
        self.assertContains(response, f'data-modal="req-edit-{req.pk}"')
        self.assertContains(response, 'سيتم حذف طلب الحصر ووحداته نهائيًا. متابعة؟')

    def test_request_edit_and_delete_are_blocked_by_existing_needs(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        for unit in (self.unit_a, self.unit_b):
            actions = self._actions_by_unit(response)[unit.pk]
            self.assertNotIn('تعديل الطلب', actions)
            self.assertNotIn('حذف الطلب', actions)
        self.client.post(self.url(), {
            'action': 'edit-request', 'req': self.survey_request.pk,
            'req_title': 'محاولة تعديل ممنوعة',
            'req_units': json.dumps([self.target_org.code]),
            'req_approver': self.approver.code,
        })
        self.client.post(self.url(), {
            'action': 'delete-request', 'req': self.survey_request.pk,
        })
        self.survey_request.refresh_from_db()
        self.assertEqual(self.survey_request.title, 'طلب الإجراءات')
        self.assertTrue(self.survey_request.units.filter(pk=self.unit_a.pk).exists())

    def test_request_edit_and_delete_are_blocked_after_unit_start_or_delegation(self):
        req = self._add_pending_request()
        unit = req.units.get()
        unit.started_at = timezone.now()
        unit.save(update_fields=['started_at'])
        self.client.force_login(self.reviewer)
        actions = self._actions_by_unit(self.client.get(self.url()))[unit.pk]
        self.assertNotIn('تعديل الطلب', actions)
        self.assertNotIn('حذف الطلب', actions)
        self.client.post(self.url(), {
            'action': 'delete-request', 'req': req.pk,
        })
        self.assertTrue(NeedsSurveyRequest.objects.filter(pk=req.pk).exists())

        unit.started_at = None
        unit.save(update_fields=['started_at'])
        NeedsSurveyDelegation.objects.create(
            survey_unit=unit, username=self.enterer.username,
            full_name=self.enterer.display_name, created_by=self.reviewer.username,
        )
        actions = self._actions_by_unit(self.client.get(self.url()))[unit.pk]
        self.assertNotIn('تعديل الطلب', actions)
        self.assertNotIn('حذف الطلب', actions)
        self.client.post(self.url(), {
            'action': 'delete-request', 'req': req.pk,
        })
        self.assertTrue(NeedsSurveyRequest.objects.filter(pk=req.pk).exists())

    def test_request_delete_cascades_units_and_completes_notifications(self):
        req = self._add_pending_request('طلب للحذف')
        unit = req.units.get()
        task = Notification.objects.get(
            user=self.target_manager, subject_type='NeedsSurveyUnit', subject_id=str(unit.pk),
        )
        self.client.post(self.url(), {
            'action': 'delete-request', 'req': req.pk,
        })
        self.assertFalse(NeedsSurveyRequest.objects.filter(pk=req.pk).exists())
        self.assertFalse(NeedsSurveyUnit.objects.filter(pk=unit.pk).exists())
        task.refresh_from_db()
        self.assertIsNotNone(task.completed_at)
        self.assertTrue(AuditLog.objects.filter(
            entity='NeedsSurveyRequest', entity_id=str(req.pk), action='SurveyRequestDeleted',
        ).exists())

    def test_survey_list_management_action_and_controlled_cycle_delete(self):
        cycle = NeedsSurveyCycle.objects.create(
            name='حصر قابل للحذف', target_year=2027, status=Statuses.OPEN,
            start_date='2027-01-01', end_date='2027-12-31',
        )
        req = cycle.requests.create(
            title='طلب الحذف', approver_org_unit_code=self.approver.code,
            approver_org_unit_name=self.approver.name,
        )
        unit = cycle.units.create(
            request=req, org_unit_code=self.target_org.code,
            org_unit_name=self.target_org.name,
        )
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse('training:needs_surveys'))
        row = next(row for row in response.context['table_rows'] if row['obj'].pk == cycle.pk)
        actions = {action['label']: action for action in row['actions']}
        self.assertEqual(actions['إدارة']['url'], reverse('training:survey_edit', args=[cycle.pk]))
        self.assertEqual(actions['حذف']['post'], 'delete-cycle')
        self.assertIn('متابعة؟', actions['حذف']['confirm'])

        self.client.post(reverse('training:needs_surveys'), {
            'action': 'delete-cycle', 'cycle': cycle.pk,
        })
        self.assertFalse(NeedsSurveyCycle.objects.filter(pk=cycle.pk).exists())
        self.assertFalse(NeedsSurveyUnit.objects.filter(pk=unit.pk).exists())
        self.assertTrue(AuditLog.objects.filter(
            entity='NeedsSurveyCycle', entity_id=str(cycle.pk), action='SurveyCycleDeleted',
        ).exists())

    def test_cycle_delete_is_blocked_by_needs_and_requires_reviewer(self):
        cycle = NeedsSurveyCycle.objects.create(
            name='حصر محمي باحتياج', target_year=2027, status=Statuses.OPEN,
            start_date='2027-01-01', end_date='2027-12-31',
        )
        TrainingNeed.objects.create(
            cycle=cycle, org_unit_code=self.target_org.code,
            org_unit_name=self.target_org.name, title='احتياج يمنع الحذف',
        )
        self.client.force_login(self.enterer)
        response = self.client.post(reverse('training:needs_surveys'), {
            'action': 'delete-cycle', 'cycle': cycle.pk,
        })
        self.assertEqual(response.status_code, 403)

        self.client.force_login(self.reviewer)
        response = self.client.post(reverse('training:needs_surveys'), {
            'action': 'delete-cycle', 'cycle': cycle.pk,
        }, follow=True)
        self.assertContains(response, 'توجد احتياجات مسجلة في العملية.')
        self.assertTrue(NeedsSurveyCycle.objects.filter(pk=cycle.pk).exists())

    def test_request_and_cycle_delete_reject_malformed_ids(self):
        self.client.force_login(self.reviewer)
        response = self.client.post(self.url(), {
            'action': 'delete-request', 'req': 'not-a-number',
        }, follow=True)
        self.assertContains(response, 'طلب الحصر المحدد غير صحيح.')
        response = self.client.post(reverse('training:needs_surveys'), {
            'action': 'delete-cycle', 'cycle': 'not-a-number',
        }, follow=True)
        self.assertContains(response, 'عملية الحصر المحددة غير صحيحة.')

    def test_add_request_rejects_entire_selection_when_a_unit_is_not_adopted(self):
        count = self.cycle.requests.count()
        self.client.force_login(self.reviewer)
        response = self.client.post(self.url(), {
            'action': 'add-request', 'req_title': 'طلب غير مكتمل',
            'req_units': json.dumps([self.target_org.code, 'NOT-ADOPTED']),
            'req_approver': self.approver.code,
        }, follow=True)
        self.assertContains(response, 'لم تُعتمد الوحدات NOT-ADOPTED محليًا')
        self.assertEqual(self.cycle.requests.count(), count)
        self.assertFalse(self.cycle.units.filter(org_unit_code=self.target_org.code).exists())
        self.assertFalse(Notification.objects.filter(user=self.target_manager).exists())

    def test_missing_unit_manager_notifies_creator_to_assign_owner(self):
        self.target_org.manager_file_number = ''
        self.target_org.save(update_fields=['manager_file_number'])
        self.client.force_login(self.reviewer)
        response = self.client.post(self.url(), {
            'action': 'add-request', 'req_title': 'طلب بلا مسؤول',
            'req_units': json.dumps([self.target_org.code]),
            'req_approver': self.approver.code,
        }, follow=True)
        self.assertContains(response, 'لم يُرسل إشعار للوحدات')
        req = self.cycle.requests.get(title='طلب بلا مسؤول')
        self.assertTrue(Notification.objects.filter(
            user=self.reviewer, subject_type='NeedsSurveyRequest',
            subject_id=str(req.pk), required_action='تعيين مسؤول لإدخال احتياجات الوحدات',
        ).exists())

    def test_return_notifies_unit_manager_and_submitter(self):
        self.unit_a.org_unit_code = self.target_org.code
        self.unit_a.org_unit_name = self.target_org.name
        self.unit_a.manager_file_number = self.target_org.manager_file_number
        self.unit_a.save(update_fields=[
            'org_unit_code', 'org_unit_name', 'manager_file_number'])
        self.survey_request.status = 'Submitted'
        self.survey_request.submitted_by = self.reviewer.username
        self.survey_request.save(update_fields=['status', 'submitted_by'])
        self.client.force_login(self.approver_head)
        response = self.client.post(self.url(), {
            'action': 'return-request', 'req': self.survey_request.pk,
            'note': 'يرجى استكمال بيانات الاحتياج',
        })
        self.assertRedirects(response, f'{self.url()}?request={self.survey_request.pk}')
        self.assertTrue(Notification.objects.filter(
            user=self.target_manager, subject_type='NeedsSurveyRequest',
            subject_id=str(self.survey_request.pk), category='Action',
            body__contains='يرجى استكمال بيانات الاحتياج',
        ).exists())
        self.assertTrue(Notification.objects.filter(
            user=self.reviewer, subject_type='NeedsSurveyRequest',
            subject_id=str(self.survey_request.pk), title__startswith='إرجاع طلب حصر:',
        ).exists())

    def test_reminder_reaches_unit_manager_without_assignee(self):
        self.cycle.units.create(
            request=self.survey_request, org_unit_code=self.target_org.code,
            org_unit_name=self.target_org.name,
            manager_file_number=self.target_org.manager_file_number,
        )
        self.client.force_login(self.reviewer)
        response = self.client.post(self.url(), {'action': 'remind'})
        self.assertRedirects(response, self.url())
        self.assertTrue(Notification.objects.filter(
            user=self.target_manager, category='Action',
            aggregate_key=f'survey-reminder-{self.cycle.pk}-{self.target_manager.pk}',
        ).exists())

    def test_page_exposes_matching_csrf_token_for_ajax_forms(self):
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        self.assertContains(response, 'name="csrf-token"')

    def test_unit_timeline_includes_request_lifecycle(self):
        AuditLog.objects.create(
            actor=self.reviewer, username=self.reviewer.username,
            action='SurveyRequestCreated', module='training',
            entity='NeedsSurveyRequest', entity_id=str(self.survey_request.pk),
            details='طلب الإجراءات',
        )
        self.client.force_login(self.reviewer)
        response = self.client.get(reverse('training:timeline', args=['unit', self.unit_a.pk]))
        self.assertContains(response, 'طلب الحصر: إنشاء')

    def test_detail_ignores_legacy_requests_without_units(self):
        NeedsSurveyRequest.objects.create(
            cycle=self.cycle, title='طلب قديم غير مكتمل',
            approver_org_unit_code=self.approver.code,
            approver_org_unit_name=self.approver.name,
        )
        self.client.force_login(self.reviewer)
        response = self.client.get(self.url())
        self.assertEqual([row['request'].pk for row in response.context['requests']],
                         [self.survey_request.pk])
        self.assertNotContains(response, 'طلب قديم غير مكتمل')

    def test_request_submission_waits_for_all_units(self):
        self.survey_request.units.update(assignee_username=self.enterer.username)
        self.unit_b_need.status = Statuses.DRAFT
        self.unit_b_need.draft_owner_username = self.enterer.username
        self.unit_b_need.submitted_at = None
        self.unit_b_need.save(update_fields=[
            'status', 'draft_owner_username', 'submitted_at',
        ])
        self.client.force_login(self.enterer)
        response = self.client.post(
            reverse('training:need_create'),
            self._need_payload(self.unit_a, 'احتياج وحدة ألف الجديد'),
        )
        self.assertEqual(response.status_code, 302)
        self.survey_request.refresh_from_db()
        self.assertEqual(self.survey_request.status, 'Pending')
        self.assertFalse(Notification.objects.filter(
            subject_type='NeedsSurveyRequest', subject_id=str(self.survey_request.pk),
            required_action='مراجعة طلب الحصر واعتماده',
        ).exists())

        response = self.client.post(
            reverse('training:need_edit', args=[self.unit_b_need.pk]),
            self._need_payload(self.unit_b, 'احتياج باء النهائي'),
        )
        self.assertEqual(response.status_code, 302)
        self.unit_b_need.refresh_from_db()
        self.survey_request.refresh_from_db()
        self.assertEqual(self.unit_b_need.status, Statuses.NEED_SENT)
        self.assertEqual(self.survey_request.status, 'Submitted')
        self.assertEqual(self.survey_request.submitted_by, self.enterer.username)

    def test_no_needs_marks_unit_and_reopen_creates_new_task(self):
        self.unit_a_need.delete()
        self.unit_b_need.status = Statuses.DRAFT
        self.unit_b_need.save(update_fields=['status'])
        self.unit_a.assignee_username = self.enterer.username
        self.unit_a.save(update_fields=['assignee_username'])
        task = Notification.objects.create(
            user=self.enterer, title='مهمة الوحدة', category='Action',
            subject_type='NeedsSurveyUnit', subject_id=str(self.unit_a.pk),
            aggregate_key=f'survey-unit-task-{self.unit_a.pk}-{self.enterer.pk}',
        )
        self.client.force_login(self.enterer)
        response = self.client.post(self.url(), {
            'action': 'no-needs', 'unit': self.unit_a.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.unit_a.refresh_from_db()
        self.survey_request.refresh_from_db()
        task.refresh_from_db()
        self.assertTrue(self.unit_a.no_needs)
        self.assertIsNotNone(self.unit_a.started_at)
        self.assertIsNotNone(task.completed_at)
        self.assertEqual(self.survey_request.status, 'Pending')

        self.client.post(self.url(), {'action': 'reopen-unit', 'unit': self.unit_a.pk})
        self.unit_a.refresh_from_db()
        self.assertFalse(self.unit_a.no_needs)
        self.assertTrue(Notification.objects.filter(
            user=self.enterer, subject_type='NeedsSurveyUnit',
            subject_id=str(self.unit_a.pk), completed_at__isnull=True,
        ).exists())

    def test_no_needs_submits_request_when_last_unit_becomes_ready(self):
        self.unit_a_need.delete()
        self.unit_a.assignee_username = self.enterer.username
        self.unit_a.save(update_fields=['assignee_username'])
        task = Notification.objects.create(
            user=self.enterer, title='مهمة الوحدة', category='Action',
            subject_type='NeedsSurveyUnit', subject_id=str(self.unit_a.pk),
            aggregate_key=f'survey-unit-task-{self.unit_a.pk}-{self.enterer.pk}',
        )
        self.client.force_login(self.enterer)
        response = self.client.post(self.url(), {
            'action': 'no-needs', 'unit': self.unit_a.pk,
        })
        self.assertEqual(response.status_code, 302)
        self.unit_a.refresh_from_db()
        self.survey_request.refresh_from_db()
        task.refresh_from_db()
        self.assertTrue(self.unit_a.no_needs)
        self.assertEqual(self.survey_request.status, 'Submitted')
        self.assertIsNotNone(task.completed_at)
        self.assertTrue(Notification.objects.filter(
            user=self.approver_head, subject_type='NeedsSurveyRequest',
            subject_id=str(self.survey_request.pk),
        ).exists())

        self.client.post(self.url(), {'action': 'reopen-unit', 'unit': self.unit_a.pk})
        self.unit_a.refresh_from_db()
        self.assertTrue(self.unit_a.no_needs)

    def test_returned_request_resubmission_waits_for_sent_needs(self):
        self.survey_request.status = 'Returned'
        self.survey_request.review_note = 'استكمال بيانات الوحدات'
        self.survey_request.save(update_fields=['status', 'review_note'])
        self.survey_request.units.update(assignee_username=self.enterer.username)
        for need in (self.unit_a_need, self.unit_b_need):
            need.status = Statuses.DRAFT
            need.draft_owner_username = self.enterer.username
            need.submitted_at = None
            need.save(update_fields=['status', 'draft_owner_username', 'submitted_at'])
        self.client.force_login(self.enterer)
        response = self.client.post(
            reverse('training:need_edit', args=[self.unit_a_need.pk]),
            self._need_payload(self.unit_a, 'احتياج ألف بعد الإرجاع'),
        )
        self.assertEqual(response.status_code, 302)
        self.survey_request.refresh_from_db()
        self.assertEqual(self.survey_request.status, 'Returned')

        response = self.client.post(
            reverse('training:need_edit', args=[self.unit_b_need.pk]),
            self._need_payload(self.unit_b, 'احتياج باء بعد الإرجاع'),
        )
        self.assertEqual(response.status_code, 302)
        self.survey_request.refresh_from_db()
        self.assertEqual(self.survey_request.status, 'Submitted')
        self.assertEqual(self.survey_request.submitted_by, self.enterer.username)
        self.assertEqual(self.survey_request.review_note, '')

    def test_deleting_last_blocked_draft_submits_ready_request(self):
        self.unit_a.assignee_username = self.enterer.username
        self.unit_a.save(update_fields=['assignee_username'])
        TrainingNeed.objects.create(
            cycle=self.cycle, org_unit_code=self.unit_a.org_unit_code,
            org_unit_name=self.unit_a.org_unit_name, title='احتياج ألف المرسل',
            status=Statuses.NEED_SENT, submitted_at=timezone.now(),
        )
        self.unit_a_need.status = Statuses.DRAFT
        self.unit_a_need.draft_owner_username = self.enterer.username
        self.unit_a_need.save(update_fields=['status', 'draft_owner_username'])
        self.client.force_login(self.enterer)
        response = self.client.post(
            reverse('training:need_detail', args=[self.unit_a_need.pk]),
            {'action': 'delete'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertFalse(TrainingNeed.objects.filter(pk=self.unit_a_need.pk).exists())
        self.survey_request.refresh_from_db()
        self.assertEqual(self.survey_request.status, 'Submitted')
        self.assertTrue(Notification.objects.filter(
            user=self.approver_head, subject_type='NeedsSurveyRequest',
            subject_id=str(self.survey_request.pk),
        ).exists())

    def test_cycle_cannot_close_with_pending_request(self):
        self.client.force_login(self.reviewer)
        self.client.post(self.url(), {'action': 'close'})
        self.cycle.refresh_from_db()
        self.assertEqual(self.cycle.status, Statuses.OPEN)

        self.survey_request.status = 'Approved'
        self.survey_request.save(update_fields=['status'])
        self.client.post(self.url(), {'action': 'close'})
        self.cycle.refresh_from_db()
        self.assertEqual(self.cycle.status, Statuses.CLOSED)

    def test_draft_cycle_defers_unit_tasks_until_open(self):
        draft = NeedsSurveyCycle.objects.create(
            name='حصر مسودة', target_year=2027, status=Statuses.DRAFT,
            start_date='2027-01-01', end_date='2027-12-31',
        )
        url = reverse('training:survey_detail', args=[draft.pk])
        self.client.force_login(self.reviewer)
        self.client.post(url, {
            'action': 'add-request', 'req_title': 'طلب المسودة',
            'req_units': json.dumps([self.target_org.code]),
            'req_approver': self.approver.code,
        })
        unit = draft.units.get()
        self.assertFalse(Notification.objects.filter(
            user=self.target_manager, subject_type='NeedsSurveyUnit', subject_id=str(unit.pk),
        ).exists())

        self.client.post(url, {'action': 'open'})
        self.assertTrue(Notification.objects.filter(
            user=self.target_manager, subject_type='NeedsSurveyUnit', subject_id=str(unit.pk),
            completed_at__isnull=True,
        ).exists())

    def test_delegate_can_enter_need_and_task_completes_on_automatic_submission(self):
        self.enterer.employee_file_number = 'ENT-1'
        self.enterer.save(update_fields=['employee_file_number'])
        self.client.force_login(self.reviewer)
        self.client.post(self.url(), {
            'action': 'add-delegate', 'unit': self.unit_a.pk,
            'delegate_file_number': self.enterer.employee_file_number,
        })
        delegation = NeedsSurveyDelegation.objects.get(
            survey_unit=self.unit_a, username=self.enterer.username)
        task = Notification.objects.get(
            user=self.enterer, subject_type='NeedsSurveyUnit', subject_id=str(self.unit_a.pk),
        )
        self.assertEqual(delegation.created_by, self.reviewer.username)

        self.client.force_login(self.enterer)
        response = self.client.get(reverse('training:my_needs_tasks'), {'unit': self.unit_a.pk})
        self.assertContains(response, self.unit_a.org_unit_name)
        response = self.client.post(reverse('training:need_create'), {
            'survey_unit': self.unit_a.pk, 'title': 'احتياج المفوض',
            'source': 'Management', 'category': self.category.pk,
            'skill_description': 'مهارة المفوض',
            'priority': 'Medium', 'target_count': 2, 'action': 'submit',
        })
        self.assertEqual(response.status_code, 302)
        need = TrainingNeed.objects.get(title='احتياج المفوض')
        self.assertEqual(need.status, Statuses.NEED_SENT)
        self.unit_a.refresh_from_db()
        self.survey_request.refresh_from_db()
        self.assertIsNotNone(self.unit_a.started_at)
        self.assertEqual(self.survey_request.status, 'Submitted')
        task.refresh_from_db()
        self.assertIsNotNone(task.completed_at)

    def test_assignment_is_blocked_after_request_submission(self):
        self.survey_request.status = 'Submitted'
        self.survey_request.save(update_fields=['status'])
        self.client.force_login(self.reviewer)
        response = self.client.post(self.url(), {
            'action': 'assign-unit', 'unit': self.unit_a.pk,
            'assignee_file_number': self.target_manager.employee_file_number,
        })
        self.assertEqual(response.status_code, 302)
        self.unit_a.refresh_from_db()
        self.assertEqual(self.unit_a.assignee_username, '')


class SapDirectoryAdmissionTests(TestCase):
    def test_needs_reviewer_can_adopt_directory_unit(self):
        reviewer = make_user('sap_needs_reviewer', make_role('SapNeedsReviewer', [
            Caps.PORTAL, Caps.TRAINING_NEEDS_REVIEW,
        ]))
        self.client.force_login(reviewer)
        with patch('sap.views.directory.adopt_unit', return_value=({'code': 'TARGET'}, '')) as adopt:
            response = self.client.post(reverse('sap:directory_adopt', args=['TARGET']))
        self.assertEqual(response.status_code, 200)
        adopt.assert_called_once_with('TARGET', actor=reviewer)


class MasterDeleteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user('master_admin', make_role('MasterAdmin', [
            Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_MASTERS,
        ]))
        cls.viewer = make_user('master_viewer', make_role('MasterViewer', [
            Caps.PORTAL, Caps.TRAINING_VIEW,
        ]))

    def test_admin_can_delete_unreferenced_category(self):
        category = TrainingCategory.objects.create(name='تصنيف للحذف')
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse('training:categories_delete', args=[category.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(TrainingCategory.objects.filter(pk=category.pk).exists())
        self.assertTrue(AuditLog.objects.filter(entity='TrainingCategory', action='Delete').exists())

    def test_referenced_category_is_protected(self):
        category = TrainingCategory.objects.create(name='تصنيف مرتبط')
        TrainingProgram.objects.create(name='برنامج مرتبط بالتصنيف', category=category,
                                       suggested_days=1, suggested_hours=5)
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse('training:categories_delete', args=[category.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(TrainingCategory.objects.filter(pk=category.pk).exists())

    def test_viewer_cannot_delete(self):
        category = TrainingCategory.objects.create(name='تصنيف محمي')
        self.client.force_login(self.viewer)
        response = self.client.post(
            reverse('training:categories_delete', args=[category.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(TrainingCategory.objects.filter(pk=category.pk).exists())


class GroupUnitAllocationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(name='برنامج توزيع', status=Statuses.APPROVED)
        cls.entity = ExternalEntity.objects.create(name='جهة تنفيذ')
        cls.contract = Contract.objects.create(external_entity=cls.entity, contract_no='ALLOC-1',
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31), status=Statuses.ACTIVE)
        ContractProgram.objects.create(contract=cls.contract, program=cls.program, contracted_count=10, groups_count=2)
        cls.event = TrainingEvent.objects.create(program=cls.program, source='Exceptional',
            name='حدث توزيع', delivery_type='External', start_date=date(2026, 3, 1),
            end_date=date(2026, 3, 31), target_count=10, exceptional_reason='اختبار')
        cls.unit = OrgUnit.objects.create(code='ALLOC-A', name='الوحدة الأولى')
        cls.other_unit = OrgUnit.objects.create(code='ALLOC-B', name='الوحدة الثانية')
        cls.target = EventTargetUnit.objects.create(event=cls.event, org_unit_code=cls.unit.code,
            org_unit_name=cls.unit.name, required_count=6)
        cls.other_target = EventTargetUnit.objects.create(event=cls.event, org_unit_code=cls.other_unit.code,
            org_unit_name=cls.other_unit.name, required_count=4)
        cls.user = make_user('group_allocator', make_role('GroupAllocator', [Caps.PORTAL, Caps.TRAINING_VIEW, Caps.TRAINING_EVENTS]))

    def setUp(self):
        self.client.force_login(self.user)

    def payload(self, **changes):
        return {'action': 'add-group', 'name': 'مجموعة توزيع', 'capacity': 4,
                'start_date': '2026-03-10', 'end_date': '2026-03-12', 'contract': self.contract.pk,
                'unit_count_ALLOC-A': 3, 'unit_count_ALLOC-B': 1, **changes}

    def post(self, **changes):
        return self.client.post(reverse('training:event_detail', args=[self.event.pk]), self.payload(**changes))

    def test_external_group_saves_contract_entity_and_unit_counts(self):
        self.post()
        group = self.event.groups.get()
        self.assertEqual(group.external_entity, self.entity)
        self.assertEqual(group.contract, self.contract)
        self.assertEqual(dict(group.unit_allocations.values_list('target_unit__org_unit_code', 'allocated_count')),
                         {'ALLOC-A': 3, 'ALLOC-B': 1})
        self.assertEqual(group.capacity, 4)
        self.assertCountEqual(group.target_units.all(), [self.target, self.other_target])

    def test_group_creates_units_and_requests_without_manual_targets(self):
        self.event.target_units.all().delete()
        self.post()
        self.assertEqual(self.event.groups.count(), 1)
        self.assertEqual(dict(self.event.target_units.values_list('org_unit_code', 'required_count')),
                         {'ALLOC-A': 3, 'ALLOC-B': 1})
        self.assertEqual(self.event.nomination_requests.filter(status=Statuses.OPEN).count(), 2)

    def test_request_notifies_directory_manager_once_and_updates_quota(self):
        manager = make_user('allocation_manager', make_role('AllocationManager', [Caps.PORTAL, Caps.TRAINING_VIEW]))
        manager.employee_file_number = 'ALLOC-MANAGER'
        manager.save(update_fields=['employee_file_number'])
        self.unit.manager_file_number = manager.employee_file_number
        self.unit.save(update_fields=['manager_file_number'])
        self.post()
        group = self.event.groups.get()
        row = self.event.nomination_requests.get(org_unit_code=self.unit.code)
        self.assertEqual(row.manager_username, manager.username)
        self.assertEqual(Notification.objects.filter(user=manager, subject_type='NominationRequest').count(), 1)
        edit = reverse('training:event_item_edit', args=[self.event.pk, 'group', group.pk])
        self.client.post(edit, self.payload())
        self.assertEqual(Notification.objects.filter(user=manager, subject_type='NominationRequest').count(), 1)
        self.client.post(edit, self.payload(**{'unit_count_ALLOC-A': 2}))
        row.refresh_from_db()
        self.assertEqual(row.requested_count, 2)
        self.target.refresh_from_db()
        self.assertEqual(self.target.required_count, 2)
        self.client.force_login(manager)
        response = self.client.get(reverse('training:nomination_detail', args=[row.pk]))
        self.assertEqual(response.status_code, 200)

    def test_unit_summary_has_no_manual_add_action(self):
        self.post()
        response = self.client.get(reverse('training:event_detail', args=[self.event.pk]), {'tab': 'groups'})
        self.assertContains(response, 'توزيع الوحدات')
        self.assertContains(response, 'group-units-')
        self.assertNotContains(response, 'value="add-target"')

    def test_trainer_type_comes_from_catalog_even_if_posted_type_differs(self):
        from training.models import Trainer, GroupTrainer
        from training.views.events import scoped_item_form, EVENT_ITEM_TYPES, attach_item_defaults
        self.post()
        trainer = Trainer.objects.create(file_number='EXT-TRAINER', full_name='مدرب خارجي', trainer_type='External')
        form = scoped_item_form(self.event, EVENT_ITEM_TYPES['trainer'], data={
            'group': self.event.groups.get().pk, 'trainer': trainer.pk,
            'assignment_type': 'Internal', 'confirmation_status': 'Pending'})
        self.assertNotIn('assignment_type', form.fields)
        self.assertTrue(form.is_valid(), form.errors)
        row = form.save(commit=False)
        attach_item_defaults(row, self.event)
        row.save()
        self.assertEqual(GroupTrainer.objects.get(pk=row.pk).assignment_type, 'External')

    def test_group_rejects_unit_overflow_wrong_sum_and_contract_dates(self):
        cases = [{'unit_count_ALLOC-A': 11, 'unit_count_ALLOC-B': 0, 'capacity': 11},
                 {'contract': ''}, {'start_date': '2025-12-31'},
                 {'unit_count_ALLOC-A': -1, 'unit_count_ALLOC-B': 5}]
        for values in cases:
            with self.subTest(values=values):
                self.post(**values)
                self.assertFalse(self.event.groups.exists())

    def test_other_group_allocations_reduce_unit_remaining(self):
        self.post()
        self.post(**{'name': 'تجاوز', 'capacity': 7, 'unit_count_ALLOC-A': 7,
                     'unit_count_ALLOC-B': 0, 'start_date': '2026-03-15', 'end_date': '2026-03-16'})
        self.assertEqual(self.event.groups.count(), 1)

    def test_edit_excludes_own_allocation(self):
        self.post()
        group = self.event.groups.get()
        response = self.client.post(reverse('training:event_item_edit', args=[self.event.pk, 'group', group.pk]), self.payload())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(group.unit_allocations.count(), 2)

    def test_nomination_quota_checks_unit_and_remaining(self):
        self.post()
        group = self.event.groups.get()
        self.assertIsNotNone(GroupTargetAllocation.quota_error(group, None))
        Nomination.objects.create(event=self.event, group=group, target_unit=self.other_target,
            employee_file_number='ALLOC-EMP', employee_name='موظف', status='Confirmed')
        self.assertIsNotNone(GroupTargetAllocation.quota_error(group, self.other_target))
        self.assertIsNone(GroupTargetAllocation.quota_error(group, self.target))

    def test_group_creation_and_edit_use_same_quota_form(self):
        response = self.client.get(reverse('training:event_detail', args=[self.event.pk]),
                                   {'tab': 'groups'})
        self.assertContains(response, 'unit_count_ALLOC-A')
        self.assertContains(response, 'data-group-context')
        self.assertContains(response, 'أمر الإسناد الساري')

    def test_legacy_group_without_numeric_distribution_is_not_ready(self):
        from training.views.events import readiness
        group = EventGroup.objects.create(event=self.event, name='مجموعة قديمة', capacity=4,
            start_date=self.event.start_date, end_date=self.event.end_date, external_entity=self.entity)
        self.target.groups.add(group)
        checks = readiness(self.event)
        self.assertTrue(any('توزيع وحدات' in row['label'] and row['state'] == 'bad' for row in checks))


class RecordsExplorerTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.program = TrainingProgram.objects.create(name='برنامج السجل')
        cls.event = TrainingEvent.objects.create(
            program=cls.program, name='حدث سجل المؤشرات',
            start_date='2026-03-01', end_date='2026-03-03', status=Statuses.APPROVED,
        )
        cls.viewer = make_user('records_viewer', make_role('RecordsViewer', [
            Caps.PORTAL, Caps.TRAINING_VIEW,
        ]))
        cls.outsider = make_user('records_outsider', make_role('RecordsOutsider', [Caps.PORTAL]))

    def test_viewer_sees_event_within_date_range(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('training:records'), {
            'dataset': 'events', 'from': '2026-01-01', 'to': '2026-12-31',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'حدث سجل المؤشرات')

    def test_date_range_excludes_event_outside_window(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('training:records'), {'dataset': 'events', 'from': '2027-01-01'})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'حدث سجل المؤشرات')

    def test_all_datasets_render(self):
        self.client.force_login(self.viewer)
        for dataset in ('events', 'needs', 'plans', 'nominations'):
            response = self.client.get(reverse('training:records'), {'dataset': dataset})
            self.assertEqual(response.status_code, 200, dataset)

    def test_unknown_dataset_falls_back_to_events(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse('training:records'), {'dataset': 'unknown'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['dataset'], 'events')

    def test_capability_is_required(self):
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse('training:records')).status_code, 403)
