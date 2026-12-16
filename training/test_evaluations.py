from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from accounts.permissions import Caps
from .models import (EvaluationTemplate, EvaluationQuestion, EvaluationQuestionGroup,
                     EvaluationResponse, EvaluationAnswer, EvaluationPaperForm, EventEvaluationLink,
                     EventDay, AttendanceSheet, AttendanceRecord,
                     TrainingProgram, TrainingEvent, EventGroup, Nomination, Statuses)
from .tests import make_role, make_user
from .views.evaluations import (EvaluationQuestionForm, validated_answers, version_questions,
                                _questions_snapshot, pin_template_version)


class SurveyIntegrityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user('survey-review', make_role('SurveyReview', [
            Caps.TRAINING_VIEW, Caps.TRAINING_MASTERS, Caps.TRAINING_OPERATIONS]))
        cls.template = EvaluationTemplate.objects.create(name='استبيان', status=Statuses.APPROVED)
        cls.question = EvaluationQuestion.objects.create(template=cls.template, text='الرضا',
                                                        min_value=0, max_value=5)
        cls.event = TrainingEvent.objects.create(program=TrainingProgram.objects.create(name='برنامج'),
                                                name='حدث', start_date='2026-12-01', end_date='2026-12-02')
        cls.group = EventGroup.objects.create(event=cls.event, name='مجموعة', capacity=5,
                                            start_date='2026-12-01', end_date='2026-12-02')
        cls.link = EventEvaluationLink.objects.create(event=cls.event, template=cls.template)
        cls.nomination = Nomination.objects.create(event=cls.event, group=cls.group,
                                                  employee_file_number='E1', employee_name='مشارك', status='Confirmed')

    def setUp(self):
        self.client.force_login(self.user)

    def test_group_scanner_and_print_batches_do_not_mix_groups(self):
        other = EventGroup.objects.create(event=self.event, name='Other', capacity=5,
                                         start_date='2026-12-01', end_date='2026-12-02')
        own = EvaluationPaperForm.objects.create(link=self.link, group=self.group, run_no=1)
        foreign = EvaluationPaperForm.objects.create(link=self.link, group=other, run_no=2)
        query = {'link': self.link.pk, 'group': self.group.pk}
        response = self.client.get(reverse('training:evaluation_paper'), query)
        self.assertEqual(response.context['rows_total'], 1)
        self.assertEqual(response.context['next_form'], own)
        self.assertContains(response, f'name="group" value="{self.group.pk}"')
        response = self.client.get(reverse('training:evaluation_paper_print'), query)
        self.assertEqual([b['run_no'] for b in response.context['batches']], [1])
        response = self.client.post(reverse('training:evaluation_paper'),
                                    {'scan': foreign.code, 'group': self.group.pk})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(foreign.responses.exists())

    def test_saved_response_returns_to_group_scanner(self):
        paper = EvaluationPaperForm.objects.create(link=self.link, group=self.group, run_no=1)
        response = self.client.post(reverse('training:evaluation_paper'),
                                    {'scan': paper.code, 'group': self.group.pk,
                                     f'q_{self.question.pk}': '4'})
        self.assertIn(f'group={self.group.pk}', response.url)
        self.assertTrue(paper.responses.get().anonymous)

    def test_coordinator_can_create_and_print_anonymous_group_batch(self):
        response = self.client.post(reverse('training:evaluation_paper_batch'),
                                    {'link': self.link.pk, 'group': self.group.pk, 'count': 2})
        self.assertEqual(response.status_code, 302)
        self.assertIn(f'group={self.group.pk}', response.url)
        papers = list(self.link.paper_forms.all())
        self.assertEqual(len(papers), 2)
        self.assertTrue(all(p.group_id == self.group.pk and not p.nomination_id
                            and not p.employee_file_number for p in papers))
        pdf = self.client.get(response.url)
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf['Content-Type'], 'application/pdf')
        self.assertTrue(pdf.content.startswith(b'%PDF'))

    def test_coordinator_cannot_issue_certificates_even_with_approval_capability(self):
        user = make_user('coordinator-approver', make_role('CoordinatorApprover', [
            Caps.TRAINING_VIEW, Caps.TRAINING_OPERATIONS, Caps.TRAINING_APPROVE]))
        self.client.force_login(user)
        url = reverse('training:certificate_issue', args=[self.group.pk])
        self.assertIn('/events/groups/', url)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url).status_code, 403)

    def test_event_manager_can_open_issuance_and_coordinator_tab_has_no_issue_button(self):
        user = make_user('event-issuer', make_role('EventIssuer', [
            Caps.TRAINING_VIEW, Caps.TRAINING_EVENTS, Caps.TRAINING_OPERATIONS,
            Caps.TRAINING_APPROVE]))
        self.client.force_login(user)
        url = reverse('training:certificate_issue', args=[self.group.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('?tab=results&section=certificates', response.context['back_url'])
        response = self.client.get(reverse('training:group_workspace', args=[self.group.pk]),
                                   {'tab': 'certificates'})
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, url)

    def test_coordinator_survey_tab_links_to_group_printing_and_entry(self):
        response = self.client.get(reverse('training:group_workspace', args=[self.group.pk]),
                                   {'tab': 'evaluations'})
        self.assertEqual(response.status_code, 200)
        for route in ('evaluation_paper', 'evaluation_paper_print'):
            self.assertContains(response, f'{reverse("training:" + route)}?link={self.link.pk}&amp;group={self.group.pk}')

    def _attend(self, file_number='E1', name='مشارك', status='Present', group=None):
        group = group or self.group
        day, _ = EventDay.objects.get_or_create(group=group, date='2026-12-01')
        sheet, _ = AttendanceSheet.objects.get_or_create(group=group, day=day)
        return AttendanceRecord.objects.create(
            sheet=sheet, employee_file_number=file_number, employee_name=name, status=status)

    def test_invalid_numeric_answers_are_rejected(self):
        for value in ['NaN', 'Infinity', '-1', '6', '1.001', 'abc']:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                validated_answers({f'q_{self.question.pk}': value}, self.template)
        self.assertEqual(validated_answers({f'q_{self.question.pk}': '0'}, self.template)[0].number_value, 0)
        self.assertEqual(_questions_snapshot(self.template)['questions'][0]['min'], '0.00')

    def test_question_boundaries_and_choice_formats(self):
        data = dict(text='سؤال', answer_type='Number', min_value='5', max_value='1', sort_order=1)
        self.assertFalse(EvaluationQuestionForm(data, template=self.template).is_valid())
        data.update(answer_type='Choice', options='جيد\nمتوسط\nضعيف')
        self.assertTrue(EvaluationQuestionForm(data, template=self.template).is_valid())

    def test_linked_template_publishes_edits_and_protects_answered_questions(self):
        url = reverse('training:evaluation_detail', args=[self.template.pk])
        self.client.post(url, {'action': 'add-question', 'text': 'سؤال جديد',
                               'answer_type': 'Text', 'sort_order': 2})
        self.assertTrue(self.template.questions.filter(text='سؤال جديد').exists())
        latest = self.template.versions.order_by('-version_no').first()
        self.assertIsNotNone(latest)
        self.link.refresh_from_db()
        self.assertEqual(self.link.template_version_id, latest.pk)

        response = EvaluationResponse.objects.create(
            template=self.template, event=self.event, source='Paper', subject_file_number='E1')
        EvaluationAnswer.objects.create(
            response=response, question=self.question, number_value=Decimal('4'))
        self.client.post(url, {'action': 'delete-question', 'question': self.question.pk})
        self.question.refresh_from_db()
        self.assertTrue(self.question.archived)

        self.client.post(url, {'action': 'copy'})
        clone = EvaluationTemplate.objects.exclude(pk=self.template.pk).get()
        self.assertEqual(clone.status, Statuses.DRAFT)
        self.assertEqual(clone.questions.count(), 1)  # Archived questions are not copied into a new survey.
        self.assertFalse(clone.event_links.exists())

    def test_choice_options_accept_json_list(self):
        form = EvaluationQuestionForm(
            dict(text='سؤال', answer_type='Choice', options='["ممتاز", "جيد"]', sort_order=1),
            template=self.template)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.option_values, ['ممتاز', 'جيد'])

    def test_frozen_version_survives_question_deletion(self):
        version = pin_template_version(self.template, self.user)
        self.question.archived = True
        self.question.save(update_fields=['archived'])
        self.assertEqual(version_questions(self.template), [])
        frozen = version_questions(self.template, version)
        self.assertEqual([item.text for item in frozen], ['الرضا'])
        response = EvaluationResponse.objects.create(template=self.template)
        answers = validated_answers({f'q_{frozen[0].pk}': '4'}, self.template, version)
        for answer in answers:
            answer.response = response
        EvaluationAnswer.objects.bulk_create(answers)
        self.assertEqual(response.answers.get().number_value, 4)

    def test_detail_tabs_links_and_reorder(self):
        url = reverse('training:evaluation_detail', args=[self.template.pk])
        for tab in ['structure', 'links', 'history']:
            self.assertEqual(self.client.get(url, {'tab': tab}).status_code, 200)

        g1 = EvaluationQuestionGroup.objects.create(title='أولى', sort_order=1)
        g2 = EvaluationQuestionGroup.objects.create(title='ثانية', sort_order=2)
        self.template.question_groups.add(g1, g2)
        q2 = EvaluationQuestion.objects.create(template=self.template, text='ثانية', sort_order=2)
        self.client.post(url, {'action': 'reorder-groups', 'order': f'{g2.pk},{g1.pk}'})
        self.assertEqual(list(self.template.question_groups.order_by('sort_order')
                              .values_list('pk', flat=True)), [g2.pk, g1.pk])
        self.client.post(url, {'action': 'reorder-questions', 'order': f'{q2.pk},{self.question.pk}'})
        self.assertEqual(self.template.questions.get(pk=q2.pk).sort_order, 1)
        self.assertEqual(self.template.questions.get(pk=self.question.pk).sort_order, 2)

        # «qid:gid» ينقل السؤال لمجموعة أخرى — وgid غير الصالح يُتجاهل
        self.client.post(url, {'action': 'reorder-questions',
                               'order': f'{self.question.pk}:{g2.pk},{q2.pk}:{g2.pk}'})
        self.assertEqual(self.template.questions.get(pk=self.question.pk).group_id, g2.pk)
        self.assertEqual(self.template.questions.get(pk=q2.pk).group_id, g2.pk)
        self.client.post(url, {'action': 'reorder-questions',
                               'order': f'{self.question.pk}:99999,{q2.pk}:{g2.pk}'})
        self.assertEqual(self.template.questions.get(pk=self.question.pk).group_id, g2.pk)

        self.client.post(url, {'action': 'link-update', 'link': self.link.pk,
                               'opens_at': '2026-11-01T09:00', 'closes_at': '2026-12-31T18:00',
                               'active': 'on', 'tab': 'links'})
        self.link.refresh_from_db()
        self.assertTrue(self.link.active)
        self.assertIsNotNone(self.link.opens_at)

        program = self.event.program
        event2 = TrainingEvent.objects.create(program=program, name='حدث آخر',
                                              start_date='2026-12-05', end_date='2026-12-06')
        self.client.post(url, {'action': 'link-add', 'event': event2.pk,
                               'audience': 'Manager', 'active': 'on', 'tab': 'links'})
        link2 = EventEvaluationLink.objects.get(event=event2)
        self.assertEqual(link2.audience, 'Manager')
        self.assertIsNotNone(link2.template_version_id)

        # لا استمارات ولا ردود → حذف فعلي
        self.client.post(url, {'action': 'link-delete', 'link': link2.pk, 'tab': 'links'})
        self.assertFalse(EventEvaluationLink.objects.filter(pk=link2.pk).exists())

        # استمارة موجودة → إيقاف بدل الحذف
        from .models import EvaluationPaperForm
        EvaluationPaperForm.objects.create(link=self.link, run_no=1, group_name='مجموعة')
        self.client.post(url, {'action': 'link-delete', 'link': self.link.pk, 'tab': 'links'})
        self.link.refresh_from_db()
        self.assertFalse(self.link.active)

    def test_group_title_and_order_can_be_edited(self):
        group = EvaluationQuestionGroup.objects.create(title='قديمة', sort_order=1)
        self.template.question_groups.add(group)
        self.client.post(reverse('training:evaluation_detail', args=[self.template.pk]), {
            'action': 'update-group', 'group': group.pk, 'title': 'جديدة', 'sort_order': 7})
        group.refresh_from_db()
        self.assertEqual((group.title, group.sort_order), ('جديدة', 7))

    def test_question_move_reorders_sequentially(self):
        second = EvaluationQuestion.objects.create(
            template=self.template, text='ثاني', answer_type='Text', sort_order=2)
        self.client.post(reverse('training:evaluation_detail', args=[self.template.pk]), {
            'action': 'move-question', 'item': second.pk, 'direction': 'up'})
        orders = dict(self.template.questions.values_list('pk', 'sort_order'))
        self.assertLess(orders[second.pk], orders[self.question.pk])

    def test_paper_response_has_no_employee_identity_and_is_not_duplicated(self):
        paper = EvaluationPaperForm.objects.create(link=self.link, group=self.group)
        payload = {'scan': paper.code, f'q_{self.question.pk}': '4', 'nomination': self.nomination.pk}
        self.client.post(reverse('training:evaluation_paper'), payload)
        self.client.post(reverse('training:evaluation_paper'), payload)
        response = EvaluationResponse.objects.get(paper_form=paper)
        # الموضوع هو البرنامج المُقيَّم — لا هوية الموظف المجهول
        self.assertEqual(response.subject_file_number, '')
        self.assertEqual(response.subject_name, 'برنامج')
        self.assertTrue(response.anonymous)
        paper.refresh_from_db()
        self.assertIsNone(paper.nomination_id)
        self.assertEqual(paper.employee_file_number, '')
        self.assertEqual(response.answers.count(), 1)

    def test_empty_paper_correction_preserves_previous_answers(self):
        from .views.evaluations import EvaluationPaperView
        paper = EvaluationPaperForm.objects.create(link=self.link, group=self.group, status='Used')
        response = EvaluationResponse.objects.create(template=self.template, event=self.event, source='Paper', paper_form=paper)
        EvaluationAnswer.objects.create(response=response, question=self.question, number_value=Decimal('4'))
        result = self.client.post(reverse('training:evaluation_paper'), {
            'scan': paper.code, 'action': 'correct', 'reason': 'تصحيح', 'revision': EvaluationPaperView._revision(response)})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(response.answers.get().number_value, 4)

    def test_question_editor_and_preview_render(self):
        for route in ['evaluation_detail', 'evaluation_preview']:
            result = self.client.get(reverse('training:' + route, args=[self.template.pk]))
            self.assertEqual(result.status_code, 200)

    def test_print_batch_codes_are_unique(self):
        result = self.client.post(reverse('training:evaluation_paper_batch'), {
            'link': self.link.pk, 'group': self.group.pk, 'count': 2})
        self.assertEqual(result.status_code, 302)
        codes = list(EvaluationPaperForm.objects.values_list('code', flat=True))
        self.assertEqual(len(codes), 2)
        self.assertEqual(len(set(codes)), 2)
        self.assertTrue(all(codes))
        self.assertFalse(EvaluationPaperForm.objects.filter(template_version__isnull=True).exists())
        self.assertFalse(EvaluationPaperForm.objects.exclude(employee_file_number='').exists())

    def test_two_anonymous_forms_have_independent_responses(self):
        for value in ('2', '4'):
            paper = EvaluationPaperForm.objects.create(link=self.link, group=self.group)
            self.client.post(reverse('training:evaluation_paper'), {'scan': paper.code, f'q_{self.question.pk}': value})
        self.assertEqual(EvaluationResponse.objects.filter(source='Paper', subject_file_number='').count(), 2)

    def test_printed_version_survives_template_updates(self):
        self.client.post(reverse('training:evaluation_paper_batch'), {
            'link': self.link.pk, 'group': self.group.pk, 'count': 1})
        paper = EvaluationPaperForm.objects.get()
        old_version = paper.template_version_id
        self.client.post(reverse('training:evaluation_detail', args=[self.template.pk]), {
            'action': 'add-question', 'text': 'سؤال لاحق', 'answer_type': 'Text', 'sort_order': 2})
        result = self.client.get(reverse('training:evaluation_paper'), {'scan': paper.code})
        self.assertNotContains(result, 'سؤال لاحق')
        paper.refresh_from_db()
        self.assertEqual(paper.template_version_id, old_version)

    def test_invalid_submission_does_not_consume_blank_form(self):
        paper = EvaluationPaperForm.objects.create(link=self.link, group=self.group)
        self.client.post(reverse('training:evaluation_paper'), {
            'scan': paper.code,
            f'q_{self.question.pk}': '9'})
        paper.refresh_from_db()
        self.assertEqual(paper.status, 'Printed')
        self.assertIsNone(paper.nomination_id)

    def test_blank_form_selection_opens_answers(self):
        paper = EvaluationPaperForm.objects.create(link=self.link, group=self.group)
        result = self.client.get(reverse('training:evaluation_paper'), {
            'scan': paper.code})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.context['current_form'].pk, paper.pk)
        self.assertNotContains(result, 'name="nomination"')

    def test_frozen_question_bounds_apply_to_answers(self):
        version = pin_template_version(self.template, self.user)
        EvaluationQuestion.objects.filter(pk=self.question.pk).update(max_value=10)
        with self.assertRaises(ValidationError):
            validated_answers({f'q_{self.question.pk}': '8'}, self.template, version)

    def test_pdf_batch_is_renderable(self):
        import os
        from pathlib import Path
        EvaluationQuestion.objects.create(template=self.template, text='هل تحقق الهدف؟', answer_type='YesNo', sort_order=2)
        EvaluationQuestion.objects.create(template=self.template, text='تقييم التجربة', answer_type='Choice',
                                          options='ممتاز، جيد جدًا، جيد، متوسط، ضعيف', sort_order=3)
        EvaluationQuestion.objects.create(template=self.template, text='مقترحات التحسين', answer_type='Text', sort_order=4)
        EvaluationPaperForm.objects.create(link=self.link, group=self.group, group_name=self.group.name)
        response = self.client.get(reverse('training:evaluation_paper_print'), {
            'link': self.link.pk, 'batch': 1})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b'%PDF'))
        if os.environ.get('SURVEY_REVIEW_PDF'):
            Path('.tmp/survey-review.pdf').write_bytes(response.content)

    def test_unlink_preserves_printed_forms(self):
        form = EvaluationPaperForm.objects.create(link=self.link, group=self.group)
        self.client.post(reverse('training:event_evaluation_unlink', args=[self.event.pk, self.link.pk]))
        self.link.refresh_from_db()
        self.assertFalse(self.link.active)
        self.assertTrue(EvaluationPaperForm.objects.filter(pk=form.pk).exists())

    def test_absent_participant_cannot_answer(self):
        self.user.employee_file_number = 'E1'
        self.user.save(update_fields=['employee_file_number'])
        self._attend(status='Absent')
        response = self.client.get(reverse('training:evaluate', args=[self.template.pk, self.event.pk]))
        self.assertEqual(response.status_code, 403)

    def test_present_participant_can_answer_without_confirmed_nomination(self):
        self.user.employee_file_number = 'E1'
        self.user.save(update_fields=['employee_file_number'])
        self.nomination.delete()
        self._attend(status='Present')
        self.assertEqual(self.client.get(
            reverse('training:evaluate', args=[self.template.pk, self.event.pk])).status_code, 200)

    def test_scale_choice_answer_stores_numeric_score(self):
        scale_question = EvaluationQuestion.objects.create(
            template=self.template, text='التقييم العام', answer_type='Choice',
            options='ممتاز\nجيد جدًا\nجيد\nمتوسط\nضعيف', sort_order=2)
        answers = validated_answers({f'q_{scale_question.pk}': 'جيد'}, self.template)
        self.assertEqual(answers[0].option_value, 'جيد')
        self.assertEqual(answers[0].number_value, 3)
        plain = EvaluationQuestion.objects.create(
            template=self.template, text='اختيار عادي', answer_type='Choice',
            options='نعم\nلا', sort_order=3)
        answers = validated_answers({f'q_{plain.pk}': 'نعم'}, self.template)
        self.assertIsNone(answers[0].number_value)

    def test_manager_responds_for_subordinate(self):
        from accounts.models import Employee
        Employee.objects.create(file_number='E1', full_name='مرؤوس', manager_file_number='MGR1')
        self._attend(file_number='E1', name='مرؤوس')
        manager = make_user('eval-manager', make_role('EvalManager', [Caps.TRAINING_VIEW]))
        manager.employee_file_number = 'MGR1'
        manager.save(update_fields=['employee_file_number'])
        link = EventEvaluationLink.objects.create(
            event=self.event, template=self.template, audience='Manager')
        url = (reverse('training:evaluate', args=[self.template.pk, self.event.pk])
               + '?audience=Manager')
        self.client.force_login(manager)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.post(url, {f'q_{self.question.pk}': '4'})
        response = EvaluationResponse.objects.get(audience='Manager')
        self.assertEqual(response.responded_by, 'eval-manager')
        self.assertEqual(response.group_id, self.group.pk)
        self.assertEqual(response.subject_name, 'برنامج')

        outsider = make_user('eval-outsider', make_role('EvalOutsider', [Caps.TRAINING_VIEW]))
        outsider.employee_file_number = 'MGR9'
        outsider.save(update_fields=['employee_file_number'])
        self.client.force_login(outsider)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_response_detail_and_print_landing_render(self):
        response = EvaluationResponse.objects.create(
            template=self.template, event=self.event, responded_by='someone')
        EvaluationAnswer.objects.create(
            response=response, question=self.question, number_value=Decimal('4'))
        self.assertEqual(self.client.get(
            reverse('training:evaluation_response_detail', args=[response.pk])).status_code, 200)
        self.assertEqual(self.client.get(
            reverse('training:evaluation_paper_print')).status_code, 200)

    def test_events_only_user_can_link_template_to_event(self):
        events_user = make_user('eval-events', make_role('EvalEvents', [
            Caps.TRAINING_VIEW, Caps.TRAINING_EVENTS]))
        event = TrainingEvent.objects.create(
            program=self.event.program, name='حدث النطاق', created_by=events_user,
            start_date='2026-12-10', end_date='2026-12-11')
        self.client.force_login(events_user)
        self.client.post(reverse('training:evaluation_detail', args=[self.template.pk]), {
            'action': 'link-add', 'event': event.pk, 'audience': 'Trainee', 'active': 'on',
            'tab': 'links'})
        self.assertTrue(EventEvaluationLink.objects.filter(event=event, template=self.template).exists())

    def test_update_template_publishes_new_version_for_linked_survey(self):
        before = self.template.versions.count()
        self.client.post(reverse('training:evaluation_detail', args=[self.template.pk]), {
            'action': 'update-template', 'name': 'استبيان محدث', 'type': 'Program',
            'audience': 'Trainee', 'description': 'وصف جديد', 'tab': 'structure'})
        self.template.refresh_from_db()
        self.link.refresh_from_db()
        self.assertEqual(self.template.versions.count(), before + 1)
        self.assertEqual(self.link.template_version.version_no, self.template.version_no)
        self.assertEqual(self.link.template_version.name, 'استبيان محدث')

    def test_relink_after_delete_publishes_pending_changes(self):
        url = reverse('training:evaluation_detail', args=[self.template.pk])
        self.client.post(url, {'action': 'link-delete', 'link': self.link.pk, 'tab': 'links'})
        self.assertFalse(EventEvaluationLink.objects.filter(pk=self.link.pk).exists())
        before = self.template.versions.count()
        self.client.post(url, {'action': 'add-question', 'text': 'سؤال أثناء إلغاء الربط',
                               'answer_type': 'Text', 'sort_order': 2})
        self.assertEqual(self.template.versions.count(), before)
        self.client.post(url, {'action': 'link-add', 'event': self.event.pk,
                               'audience': 'Trainee', 'active': 'on', 'tab': 'links'})
        link = EventEvaluationLink.objects.get(event=self.event, template=self.template)
        self.assertEqual(link.template_version.version_no, self.template.version_no)
        self.assertIn('سؤال أثناء إلغاء الربط',
                      [item['text'] for item in link.template_version.questions_snapshot['questions']])

    def test_archiving_last_question_stops_template_and_links(self):
        self.client.post(reverse('training:evaluation_detail', args=[self.template.pk]), {
            'action': 'delete-question', 'question': self.question.pk, 'tab': 'structure'})
        self.template.refresh_from_db()
        self.link.refresh_from_db()
        self.question.refresh_from_db()
        self.assertTrue(self.question.archived)
        self.assertEqual(self.template.status, Statuses.STOPPED)
        self.assertFalse(self.link.active)

    def test_invalid_group_order_does_not_save_or_publish(self):
        group = EvaluationQuestionGroup.objects.create(title='قديمة', sort_order=1)
        self.template.question_groups.add(group)
        before = self.template.versions.count()
        self.client.post(reverse('training:evaluation_detail', args=[self.template.pk]), {
            'action': 'update-group', 'group': group.pk, 'title': 'جديدة', 'sort_order': 'abc'})
        group.refresh_from_db()
        self.assertEqual(group.title, 'قديمة')
        self.assertEqual(self.template.versions.count(), before)

    def test_paper_entry_and_reprint_survive_unlink(self):
        paper = EvaluationPaperForm.objects.create(link=self.link, group=self.group)
        self.link.active = False
        self.link.save(update_fields=['active'])
        detail = self.client.get(reverse('training:evaluation_paper_print'),
                                 {'link': self.link.pk, 'batch': paper.run_no})
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(detail.content.startswith(b'%PDF'))
        self.assertEqual(self.client.get(reverse('training:evaluation_paper'),
                                         {'scan': paper.code}).status_code, 200)
        self.client.post(reverse('training:evaluation_paper'),
                         {'scan': paper.code, f'q_{self.question.pk}': '3'})
        self.assertTrue(EvaluationResponse.objects.filter(paper_form=paper).exists())

    def test_anonymous_electronic_response_hides_identity_in_report(self):
        from .report_builder import ReportFilters, _build_evaluations
        self.user.employee_file_number = 'E1'
        self.user.save(update_fields=['employee_file_number'])
        self._attend()
        self.client.post(reverse('training:evaluate', args=[self.template.pk, self.event.pk]), {
            f'q_{self.question.pk}': '4', 'anonymous': 'on'})
        response = EvaluationResponse.objects.get(source='SelfService')
        self.assertTrue(response.anonymous)
        detail = self.client.get(reverse('training:evaluation_response_detail', args=[response.pk]))
        self.assertContains(detail, 'مخفي')
        rows = _build_evaluations(ReportFilters({}), self.user, None, [])
        self.assertEqual(rows[0]['المقيّم'], 'مجهول')

    def test_evaluation_pages_have_no_inline_styles(self):
        detail = self.client.get(reverse('training:evaluation_detail', args=[self.template.pk]))
        self.assertNotContains(detail, 'style="')
        paper = self.client.get(reverse('training:evaluation_paper'), {'link': self.link.pk})
        self.assertNotContains(paper, 'style="')

    def test_link_actions_respect_event_scope(self):
        from accounts.models import Role
        events_user = make_user('eval-scoped-events', make_role('EvalScopedEvents', [
            Caps.TRAINING_VIEW, Caps.TRAINING_EVENTS], scope=Role.SCOPE_ORG))
        self.client.force_login(events_user)
        url = reverse('training:evaluation_detail', args=[self.template.pk])
        response = self.client.post(url, {'action': 'link-update', 'link': self.link.pk,
                                          'active': 'on', 'tab': 'links'})
        self.assertEqual(response.status_code, 403)
        response = self.client.post(url, {'action': 'link-delete', 'link': self.link.pk,
                                          'tab': 'links'})
        self.assertEqual(response.status_code, 403)
        self.assertTrue(EventEvaluationLink.objects.filter(pk=self.link.pk).exists())
        detail = self.client.get(url, {'tab': 'links'})
        self.assertNotIn(self.link, list(detail.context['links']))

    def test_cancelled_groups_are_excluded_from_print_forms(self):
        cancelled = EventGroup.objects.create(
            event=self.event, name='ملغاة', capacity=5, status=Statuses.CANCELLED,
            start_date='2026-12-01', end_date='2026-12-02')
        result = self.client.get(reverse('training:evaluation_paper_print'),
                                 {'link': self.link.pk})
        self.assertNotIn(cancelled, list(result.context['print_groups']))
        self.assertIn(self.group, list(result.context['print_groups']))

    def test_unused_template_can_be_archived_and_deleted(self):
        unused = EvaluationTemplate.objects.create(name='استبيان غير مستخدم')
        url = reverse('training:evaluation_detail', args=[unused.pk])
        self.client.post(url, {'action': 'archive-template', 'tab': 'structure'})
        unused.refresh_from_db()
        self.assertTrue(unused.archived)
        listed = self.client.get(reverse('training:evaluations'))
        self.assertNotContains(listed, 'استبيان غير مستخدم')
        archived = self.client.get(reverse('training:evaluations'), {'archived': '1'})
        self.assertContains(archived, 'استبيان غير مستخدم')
        self.client.post(url, {'action': 'delete-template', 'tab': 'structure'})
        self.assertFalse(EvaluationTemplate.objects.filter(pk=unused.pk).exists())
