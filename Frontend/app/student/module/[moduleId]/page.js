'use client';
import { openDocument } from '@/lib/documents';

import { useState, useEffect, useCallback, useRef, Suspense, memo, useMemo } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import dynamic from 'next/dynamic';
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { MathText } from "@/components/MathText";
import AnswerComparison from "@/components/student/AnswerComparison";
import ScoreBreakdown from "@/components/student/ScoreBreakdown";
import FeedbackPanel, { hasWrittenFeedback } from "@/components/student/FeedbackPanel";
import { STATUS_STYLES, StatusDot, QuestionStatusBadge } from "@/components/student/QuestionStatus";
import AttemptSummary from "@/components/student/AttemptSummary";
import { attemptSummary, feedbackCounts, questionStatus } from "@/lib/feedbackState.mjs";
import {
  BookOpen,
  FileText,
  HelpCircle,
  User,
  Calendar,
  Clock,
  CheckCircle,
  AlertCircle,
  Download,
  Play,
  Brain,
  Target,
  MessageSquare,
  Eye,
  ArrowLeft,
  ArrowRight,
  ClipboardList,
  RefreshCw
} from "lucide-react";
import { apiClient, auth } from "@/lib/auth";
import { FullPageLoader } from '@/components/LoadingSpinner';
import { ErrorAlert } from '@/components/ErrorAlert';
import { PageLoadingSkeleton, CardSkeleton } from '@/components/SkeletonLoader';
import { Skeleton } from "@/components/ui/skeleton";
import { getErrorMessage } from '@/lib/errorMessages';
import { FeedbackCritique } from '@/components/FeedbackCritique';
import { FeedbackStatusIndicator } from '@/components/FeedbackStatusIndicator';
import {
  FeedbackGeneratingBanner,
  FeedbackSkeletonCard,
  QuestionFeedbackLoader,
  AllQuestionsLoader
} from '@/components/FeedbackLoader';

// Keep the lightweight student tabs in the page bundle so they update together.
import ChatTab from './ChatTab';
import SurveyTab from './SurveyTab';

const ModuleConsentModal = dynamic(() => import('@/components/ModuleConsentModal'), {
  loading: () => null,
  ssr: false
});

// current_attempt is capped at max_attempts, even after the final submission.
function latestSubmission(status) {
  if (status?.submissions?.length) {
    return Math.max(...status.submissions.map(row => row.attempt));
  }
  return status?.all_attempts_done ? status.max_attempts : (status?.current_attempt || 1) - 1;
}

const StudentModuleContent = memo(function StudentModuleContent() {
  const params = useParams();
  const router = useRouter();
  const searchParams = useSearchParams();
  const moduleId = params?.moduleId;

  // Prevent SSR - ensure we only render on client
  const [isClient, setIsClient] = useState(false);

  useEffect(() => {
    setIsClient(true);
  }, []);

  // Get tab from URL parameter, default to "assignments"
  const initialTab = searchParams.get('tab') || 'assignments';
  const [activeTab, setActiveTab] = useState(initialTab);
  const [feedbackChat, setFeedbackChat] = useState(null);
  const feedbackRequestSequence = useRef(0);

  // Sync activeTab with URL parameter changes (important for redirects)
  // Only sync when URL changes, not when activeTab changes (to prevent race condition)
  useEffect(() => {
    setActiveTab(initialTab);
  }, [initialTab]);

  // State declarations - MUST come before useEffect hooks
  const [moduleAccess, setModuleAccess] = useState(null);
  const [moduleData, setModuleData] = useState(null);
  const [documents, setDocuments] = useState([]);
  const [questions, setQuestions] = useState([]);
  const [assignments, setAssignments] = useState([]);
  const [userProgress, setUserProgress] = useState({});
  const [feedbackByAttempt, setFeedbackByAttempt] = useState({}); // Group feedback by attempt number
  const [selectedAttempt, setSelectedAttempt] = useState(1); // Currently selected attempt to view
  const [submissionStatus, setSubmissionStatus] = useState(null); // Track submission status
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [feedbackStatus, setFeedbackStatus] = useState(null); // Track real-time feedback generation status
  const [isPolling, setIsPolling] = useState(false); // Track if we're actively polling
  const [pollCount, setPollCount] = useState(0); // Track number of polling attempts
  const [useSSE, setUseSSE] = useState(true); // Try SSE first, fall back to polling
  const eventSourceRef = useRef(null); // Ref for SSE EventSource connection
  const [answeredQuestions, setAnsweredQuestions] = useState({}); // Track which questions were answered
  const teacherAttempt = Object.keys(feedbackByAttempt).map(Number)
    .filter(attempt => Object.values(feedbackByAttempt[attempt]).some(row => row.teacher_grade))
    .sort((a, b) => b - a)[0];
  const [cleaningUp, setCleaningUp] = useState(false); // Track cleanup in progress
  const [regeneratingAll, setRegeneratingAll] = useState(false); // Track regenerate all in progress
  // Consent modal state
  const [showConsentModal, setShowConsentModal] = useState(false);
  const [consentChecked, setConsentChecked] = useState(false);

  // Survey status state
  const [surveySubmitted, setSurveySubmitted] = useState(false);
  const [surveyRequired, setSurveyRequired] = useState(false);

  // Mastery learning state
  const [masteryState, setMasteryState] = useState(null);
  const [masteryLoading, setMasteryLoading] = useState(false);

  // Check if chatbot is enabled based on module settings
  const feedbackWithheld = moduleData?.assignment_config?.features?.multiple_attempts?.show_feedback_after_each === false
    && !submissionStatus?.all_attempts_done;
  const isChatbotEnabled = moduleData?.assignment_config?.features?.chatbot_feedback?.enabled ?? true;

  // Memoize expensive computations to avoid recalculating on every render
  const questionTypeCounts = useMemo(() => {
    if (!questions || questions.length === 0) return [];
    const counts = {};
    for (const q of questions) {
      const t = q?.type || 'unknown';
      counts[t] = (counts[t] || 0) + 1;
    }
    const typeConfig = {
      mcq: { label: 'Multiple Choice', color: 'bg-green-500' },
      mcq_multiple: { label: 'MCQ (Multiple)', color: 'bg-emerald-500' },
      short: { label: 'Short Answer', color: 'bg-yellow-500' },
      long: { label: 'Long Answer', color: 'bg-teal-500' },
      fill_blank: { label: 'Fill in Blanks', color: 'bg-teal-500' },
      multi_part: { label: 'Multi-Part', color: 'bg-teal-500' },
    };
    return Object.entries(counts)
      .filter(([type]) => typeConfig[type])
      .map(([type, count]) => ({ type, count, ...typeConfig[type] }));
  }, [questions]);

  const feedbackData = useMemo(() => feedbackByAttempt[selectedAttempt] || {}, [feedbackByAttempt, selectedAttempt]);
  const submission = submissionStatus?.submissions?.find(row => row.attempt === selectedAttempt);
  const feedbackStats = useMemo(() => attemptSummary(
    questions, feedbackData, submission?.questions_count ?? submission?.questions_submitted
  ), [questions, feedbackData, submission]);

  // A submitted final stays selectable while grading or approval is pending.
  const finalAttempt = submissionStatus?.max_attempts || 2;
  const finalSubmitted = latestSubmission(submissionStatus) === finalAttempt;
  const visibleAttempts = useMemo(() => {
    const attempts = new Set(Object.keys(feedbackByAttempt).map(Number));
    if (finalSubmitted) attempts.add(finalAttempt);
    return [...attempts].sort((a, b) => a - b);
  }, [feedbackByAttempt, finalSubmitted, finalAttempt]);

  // Check if student has submitted consent for this module
  const checkConsentStatus = useCallback(async (access) => {
    try {
      // First, check localStorage for consent status (persists across sessions)
      const consentKey = `consent_${moduleId}_${access.studentId}`;
      const storedConsent = localStorage.getItem(consentKey);

      if (storedConsent) {
        console.log('✅ Consent already submitted (found in localStorage), skipping check');
        setConsentChecked(true);
        return;
      }

      // If not in localStorage, check via API
      const response = await apiClient.get(
        `/api/modules/${moduleId}/consent/${encodeURIComponent(access.studentId)}`
      );

      const { has_consented, is_enrolled, consent_status } = response;

      console.log('🔍 Consent API response:', {
        has_consented,
        is_enrolled,
        consent_status,
        waiver_status: consent_status // consent_status = waiver_status from backend
      });

      // If student has already consented (waiver_status is not NULL), store it in localStorage
      if (has_consented) {
        localStorage.setItem(consentKey, 'true');
        console.log('✅ Consent found in database (waiver_status not NULL), saved to localStorage');
        setConsentChecked(true);
        return; // Don't show modal
      }

      // If module requires consent and student hasn't consented (waiver_status is NULL)
      if (is_enrolled && !has_consented) {
        console.log('⚠️ Showing consent modal - waiver_status is NULL');
        setShowConsentModal(true);
      } else {
        console.log('✅ Not showing consent modal - student not enrolled or already consented');
      }

      setConsentChecked(true);
    } catch (error) {
      console.error('Failed to check consent status:', error);
      setConsentChecked(true); // Allow access if check fails
    }
  }, [moduleId]);

  const handleConsentSubmitted = (consentStatus) => {
    console.log('Consent submitted:', consentStatus);

    // Store consent in localStorage (persists across sessions)
    if (moduleAccess) {
      const consentKey = `consent_${moduleId}_${moduleAccess.studentId}`;
      localStorage.setItem(consentKey, 'true');
      console.log('✅ Consent saved to localStorage');

      // Also update sessionStorage to mark consent as submitted
      const accessData = { ...moduleAccess, consentSubmitted: true, consentStatus };
      sessionStorage.setItem('student_module_access', JSON.stringify(accessData));
      setModuleAccess(accessData);
    }

    setShowConsentModal(false);
    setConsentChecked(true);
  };

  // Mask student ID to show only last 2 digits
  const maskStudentId = (studentId) => {
    if (!studentId) return '';
    const idStr = String(studentId);
    if (idStr.length <= 2) return idStr;
    const lastTwo = idStr.slice(-2);
    const masked = '*'.repeat(idStr.length - 2);
    return masked + lastTwo;
  };

  // Ignore answers returned after the student switches attempts.
  useEffect(() => {
    let active = true;
    const currentFeedback = feedbackByAttempt[selectedAttempt] || {};
    setAnsweredQuestions(Object.fromEntries(Object.keys(currentFeedback).map(id => [id, true])));

    const updateAnsweredQuestionsForAttempt = async () => {
      if (!moduleAccess?.studentId) return;

      try {
        // Fetch answers for the selected attempt only
        const answersResponse = await apiClient.get(
          `/api/student/modules/${moduleId}/my-answers?student_id=${encodeURIComponent(moduleAccess.studentId)}&attempt=${selectedAttempt}`
        );
        const submittedAnswers = answersResponse?.data || answersResponse || [];

        // Build answered map for this specific attempt with content validation
        const answeredMap = {};
        submittedAnswers.forEach(answer => {
          if (!answer || !answer.question_id) return;

          // Extract answer content
          let answerContent = null;
          if (typeof answer.answer === 'object' && answer.answer) {
            // Debug log
            console.log(`📋 Answer for question ${answer.question_id}:`, answer.answer);

            // Check for different answer formats
            if (answer.answer.text_response) {
              answerContent = answer.answer.text_response;
            } else if (answer.answer.selected_option_id) {
              answerContent = answer.answer.selected_option_id;
            } else if (answer.answer.selected_option) {
              answerContent = answer.answer.selected_option;
            } else if (answer.answer.selected_options) {
              // MCQ Multiple
              answerContent = Array.isArray(answer.answer.selected_options) && answer.answer.selected_options.length > 0 ? 'answered' : '';
              console.log(`  ✓ MCQ Multiple detected:`, answer.answer.selected_options);
            } else if (answer.answer.blanks) {
              // Fill-in-the-Blank
              const blanks = answer.answer.blanks;
              answerContent = (typeof blanks === 'object' && Object.keys(blanks).length > 0) ? 'answered' : '';
              console.log(`  ✓ Fill-blank detected:`, blanks, '=> Keys:', Object.keys(blanks).length);
            } else if (answer.answer.sub_answers) {
              // Multi-Part
              const subAnswers = answer.answer.sub_answers;
              answerContent = (typeof subAnswers === 'object' && Object.keys(subAnswers).length > 0) ? 'answered' : '';
              console.log(`  ✓ Multi-part detected:`, subAnswers);
            } else {
              answerContent = "";
              console.log(`  ⚠️ No recognized format for question ${answer.question_id}`);
            }
          } else if (typeof answer.answer === 'string') {
            answerContent = answer.answer;
          }

          // Only mark as answered if content is non-empty and not just whitespace
          if (answerContent && (answerContent === 'answered' || String(answerContent).trim())) {
            answeredMap[answer.question_id] = true;
          }
        });

        // Also include questions that have feedback (in case answers were deleted but feedback exists)
        Object.keys(currentFeedback).forEach(questionId => {
          answeredMap[questionId] = true;
        });

        if (active) setAnsweredQuestions(answeredMap);
        console.log(`📝 Attempt ${selectedAttempt}: ${Object.keys(answeredMap).length} questions answered`);
      } catch (err) {
        console.log(`No answers found for attempt ${selectedAttempt}`);
        // If no answers found, just use feedback as the source of truth
        const answeredMap = {};
        Object.keys(currentFeedback).forEach(questionId => {
          answeredMap[questionId] = true;
        });
        if (active) setAnsweredQuestions(answeredMap);
      }
    };

    updateAnsweredQuestionsForAttempt();
    return () => { active = false; };
  }, [selectedAttempt, feedbackByAttempt, moduleAccess, moduleId]);

  const loadFeedbackForAnswers = useCallback(async (access) => {
    const timestamp = new Date().toLocaleTimeString();
    console.log(`📥 [${timestamp}] Loading feedback for module ${moduleId}, student ${access.studentId}`);

    try {
      // Use the new API endpoint to fetch all feedback from database
      const apiUrl = `/api/student/modules/${moduleId}/feedback?student_id=${access.studentId}`;
      console.log(`📥 [${timestamp}] API URL: ${apiUrl}`);

      const response = await apiClient.get(apiUrl);
      console.log(`📥 [${timestamp}] Response received:`, Array.isArray(response) ? `${response.length} items` : typeof response);

      // Group feedback by attempt
      const byAttempt = {};

      if (response && Array.isArray(response)) {
        response.forEach(feedbackItem => {
          const attempt = feedbackItem.attempt || 1;

          // Initialize attempt group if needed
          if (!byAttempt[attempt]) {
            byAttempt[attempt] = {};
          }

          // Add feedback to the attempt group - create new object reference
          byAttempt[attempt][feedbackItem.question_id] = { ...feedbackItem };

          // Log the status for debugging
          if (attempt === (submissionStatus?.current_attempt - 1 || 1)) {
            console.log(`   📋 Q${feedbackItem.question_id}: status=${feedbackItem.generation_status}, hasExplanation=${!!feedbackItem.explanation}`);
          }
        });
      }

      // Create completely new object reference to trigger React update
      // Important: counter increment will trigger useEffect to update feedbackData
      setFeedbackByAttempt(prev => {
        // Return new object only if data actually changed
        const prevKeys = JSON.stringify(Object.keys(prev).sort());
        const newKeys = JSON.stringify(Object.keys(byAttempt).sort());
        if (prevKeys === newKeys) {
          // Same attempts exist, check if any feedback changed or status updated
          let hasChanges = false;
          for (const attempt in byAttempt) {
            const prevFeedback = prev[attempt] || {};
            const newFeedback = byAttempt[attempt];
            const prevCount = Object.keys(prevFeedback).length;
            const newCount = Object.keys(newFeedback).length;

            if (prevCount !== newCount) {
              hasChanges = true;
              break;
            }

            // Check if any feedback status changed
            for (const qId in newFeedback) {
              const prevStatus = prevFeedback[qId]?.generation_status;
              const newStatus = newFeedback[qId]?.generation_status;
              if (prevStatus !== newStatus || JSON.stringify(prevFeedback[qId]) !== JSON.stringify(newFeedback[qId])) {
                console.log(`   🔄 Status changed for Q${qId}: ${prevStatus} → ${newStatus}`);
                hasChanges = true;
                break;
              }
            }

            if (hasChanges) break;
          }
          if (!hasChanges) {
            console.log('   ℹ️ No changes detected, keeping previous state');
            return prev; // No changes, return same reference
          }
        }
        console.log('   ✅ State updated with new feedback data');
        return { ...byAttempt }; // Return new reference
      });

      // feedbackByAttempt state update above already triggers dependent useEffects

      // Note: feedbackData will be set by the useEffect when selectedAttempt is determined
      // Don't set it here as selectedAttempt might still be the default value (1)

      const totalFeedback = Object.values(byAttempt).reduce((sum, attempt) => sum + Object.keys(attempt).length, 0);

      // Log feedback breakdown by attempt (helpful for debugging polling)
      const feedbackDetails = Object.keys(byAttempt).map(attemptNum => {
        const feedbackCount = Object.keys(byAttempt[attemptNum]).length;
        return `Attempt ${attemptNum}: ${feedbackCount} items`;
      }).filter(detail => !detail.includes(': 0 items')).join(', ');

      if (feedbackDetails) {
        console.log(`📊 Feedback loaded: ${feedbackDetails} (Total: ${totalFeedback})`);
      }

      // Log when feedback count changes
      const previousCount = lastFeedbackCountRef.current;
      if (previousCount !== totalFeedback) {
        const diff = totalFeedback - previousCount;
        console.log(`✅ 🎯 FEEDBACK UPDATED: ${previousCount} → ${totalFeedback} items (+${diff} new)`);
        console.log(`   📍 UI will re-render now with updated feedback!`);
        lastFeedbackCountRef.current = totalFeedback;
      } else if (totalFeedback > 0) {
        console.log(`   ℹ️ Feedback count unchanged: ${totalFeedback} items`);
      }

      return byAttempt;
    } catch (error) {
      console.error('Failed to load feedback:', error);
      // Don't fail the whole page if feedback loading fails
      return {};
    }
  }, [moduleId, submissionStatus?.current_attempt]);

  // Effect to start polling when tab changes to feedback.
  // Guard: only run once per submission attempt — not on every tab visit.
  useEffect(() => {
    const startPollingIfNeeded = async () => {
      if (activeTab !== 'feedback' || !moduleAccess || !submissionStatus) return;

      const submittedAttempt = latestSubmission(submissionStatus);
      if (!submittedAttempt || feedbackSetupAttemptRef.current === submittedAttempt) return;
      feedbackSetupAttemptRef.current = submittedAttempt;

      // Cleanup stale jobs from previous sessions
      try {
        await apiClient.post(
          `/api/student/modules/${moduleId}/cleanup-feedback?student_id=${encodeURIComponent(moduleAccess.studentId)}`
        );
      } catch (error) {
        console.warn('Cleanup failed (non-fatal):', error.message);
      }

      // Reload feedback to get latest state
      await loadFeedbackForAnswers(moduleAccess);

      // Check whether generation is still in progress
      try {
        const response = await apiClient.get(
          `/api/student/modules/${moduleId}/feedback-status?student_id=${encodeURIComponent(moduleAccess.studentId)}&attempt=${submittedAttempt}`
        );
        const status = response?.data || response || {};
        setFeedbackStatus(status);
        if (!status.all_complete && !status.waiting_for_teacher) {
          console.log('🚀 Feedback incomplete - starting polling');
          setIsPolling(true);
        } else {
          console.log('✅ All feedback already complete');
        }
      } catch (error) {
        console.warn('Feedback status check failed — starting polling to be safe:', error.message);
        setIsPolling(true);
      }
    };

    startPollingIfNeeded();
  }, [activeTab, moduleAccess, submissionStatus, moduleId, loadFeedbackForAnswers]);

  useEffect(() => {
    if (activeTab !== 'feedback' || !moduleAccess) return;
    let cancelled = false;
    apiClient.get(`/api/student/modules/${moduleId}/feedback-status?attempt=${selectedAttempt}`)
      .then(response => {
        if (!cancelled) {
          const status = response?.data || response;
          setFeedbackStatus(status);
          if (!status.all_complete && !status.waiting_for_teacher) setIsPolling(true);
        }
      })
      .catch(error => console.warn('Feedback status unavailable:', error.message));
    return () => { cancelled = true; };
  }, [activeTab, moduleAccess, moduleId, selectedAttempt]);

  // Poll for feedback generation status
  const checkFeedbackStatus = useCallback(async (access, attempt) => {
    const timestamp = new Date().toLocaleTimeString();
    console.log(`📡 [${timestamp}] Fetching feedback status for attempt ${attempt}...`);

    try {
      const response = await apiClient.get(
        `/api/student/modules/${moduleId}/feedback-status?student_id=${access.studentId}&attempt=${attempt}`
      );
      const status = response?.data || response || {};

      console.log(`📊 [${timestamp}] Status received:`, {
        ready: status.feedback_ready,
        total: status.total_questions,
        percentage: status.progress_percentage,
        complete: status.all_complete
      });

      setFeedbackStatus(status);

      // Only reload the (heavier) full feedback payload when the ready count
      // actually moved since the last tick, or this is the first check for
      // this attempt — re-fetching on every tick when nothing finished adds
      // load without helping an unprocessed job finish any sooner.
      const seen = lastKnownReadyCountRef.current;
      const readyChanged = seen.attempt !== attempt || seen.ready !== status.feedback_ready;

      if (readyChanged || status.all_complete) {
        console.log(`📥 [${timestamp}] Ready count ${seen.ready} → ${status.feedback_ready} — loading feedback data...`);
        await loadFeedbackForAnswers(access).catch(err => {
          console.log(`❌ [${timestamp}] Feedback load failed:`, err.message || err);
        });
        console.log(`✅ [${timestamp}] Feedback data loaded successfully`);
        lastKnownReadyCountRef.current = { attempt, ready: status.feedback_ready };
      } else {
        console.log(`⏭️  [${timestamp}] Ready count unchanged (${status.feedback_ready}) — skipping feedback reload`);
      }

      // If all feedback is complete, stop polling
      if (status.all_complete || status.waiting_for_teacher) {
        console.log(`🎉 [${timestamp}] All feedback generated!`);
        setIsPolling(false);
        return true; // All complete
      }

      return false; // Still generating
    } catch (error) {
      console.log(`⚠️ [${timestamp}] Feedback status check failed:`, error.message || error);
      return false; // Keep polling even if status check fails
    }
  }, [moduleId, loadFeedbackForAnswers]);

  const loadModuleContent = useCallback(async (access, retryCount = 0) => {
    const MAX_RETRIES = 2; // Page-level retries (apiClient already retries internally)

    try {
      setLoading(true);

      // Load core data first - handle errors gracefully for non-critical data
      let moduleResponse, documentsResponse, questionsResponse;

      try {
        [moduleResponse, documentsResponse, questionsResponse] = await Promise.all([
          apiClient.get(`/api/modules/${moduleId}`),
          apiClient.get(`/api/student/modules/${moduleId}/documents`).catch(err => {
            console.log('Documents loading failed (non-critical):', err.message || err);
            return { data: [] };
          }),
          apiClient.get(`/api/student/modules/${moduleId}/questions`)
        ]);
      } catch (error) {
        // If core data fails due to connection issue, retry at page level
        // (apiClient already retried 2-3 times internally, so this is a last resort)
        const isConnectionError = error.message?.includes('fetch') ||
                                 error.message?.includes('timeout') ||
                                 error.message?.includes('AbortError') ||
                                 error.message?.includes('Failed to fetch');

        if (isConnectionError) {
          if (retryCount < MAX_RETRIES) {
            const delay = 3000 * (retryCount + 1); // 3s, 6s
            console.log(`Connection issue (page retry ${retryCount + 1}/${MAX_RETRIES}), retrying in ${delay / 1000}s...`, error.message);
            setTimeout(() => {
              loadModuleContent(access, retryCount + 1);
            }, delay);
            return;
          } else {
            console.error(`Max retries (${MAX_RETRIES}) reached, giving up`);
            throw {
              message: 'Unable to connect to the server after multiple attempts. Please check your connection and try again.',
              canRetry: true,
              originalError: error
            };
          }
        }

        // For non-connection errors, throw to show error page
        throw error;
      }

      // Set data
      const moduleInfo = moduleResponse.data || moduleResponse;

      setDocuments(documentsResponse.data || documentsResponse);

      const questionsData = questionsResponse.data || questionsResponse;
      setQuestions(questionsData);

      // Run secondary calls in parallel — all non-critical, failures don't block
      const [teacherResult, surveyResult, submissionResult] = await Promise.allSettled([
        // Teacher info
        moduleInfo.teacher_id
          ? apiClient.get(`/api/users/${moduleInfo.teacher_id}`).then(r => r.data || r)
          : Promise.resolve(null),
        // Survey status
        access.studentId
          ? apiClient.get(`/api/student/modules/${moduleId}/survey/status?student_id=${access.studentId}`)
          : Promise.resolve(null),
        // Submission status
        access.studentId && questionsData.length > 0
          ? apiClient.get(`/api/student/modules/${moduleId}/submission-status?student_id=${access.studentId}`)
          : Promise.resolve(null)
      ]);

      // Process teacher info
      if (teacherResult.status === 'fulfilled' && teacherResult.value) {
        const teacherData = teacherResult.value;
        moduleInfo.teacher_name = teacherData.name || teacherData.email || 'Instructor';
      } else {
        moduleInfo.teacher_name = 'Instructor';
      }
      setModuleData(moduleInfo);

      // Process survey status
      if (surveyResult.status === 'fulfilled' && surveyResult.value) {
        setSurveySubmitted(surveyResult.value.has_submitted || false);
        setSurveyRequired(moduleInfo.survey_required || false);
      } else {
        setSurveySubmitted(false);
        setSurveyRequired(moduleInfo.survey_required || false);
      }

      // Process submission status
      let status = null;
      if (submissionResult.status === 'fulfilled' && submissionResult.value) {
        status = submissionResult.value?.data || submissionResult.value || {};
        setSubmissionStatus(status);
      } else if (access.studentId && questionsData.length > 0) {
        status = { current_attempt: 1, submissions: [], can_submit_again: true, all_attempts_done: false };
        setSubmissionStatus(status);
      }

      if (access.studentId && questionsData.length > 0) {
        // Load feedback from database - always succeeds, returns empty object on error
        const feedbackMap = await loadFeedbackForAnswers(access).catch(() => ({}));

        const submittedAttempt = latestSubmission(status);
        const attemptToShow = submittedAttempt || Math.max(1, ...Object.keys(feedbackMap).map(Number));

        setSelectedAttempt(attemptToShow);


        const selectedFeedback = feedbackMap[attemptToShow] || {};


        console.log(`✅ Showing attempt ${attemptToShow} with ${Object.keys(selectedFeedback).length} feedback items`);
        if (Object.keys(selectedFeedback).length === 0) {
          console.log('⏳ Feedback for this attempt is still being generated');
        }

        // Check if we should start polling (when on feedback tab after submission)
        if (initialTab === 'feedback') {
          if (submittedAttempt) {
            // Check feedback status to see if we need to poll
            try {
              console.log(`📊 Checking feedback completion status...`);
              const feedbackStatusCheck = await checkFeedbackStatus(access, submittedAttempt);
              if (!feedbackStatusCheck) {
                // Start polling if not all complete
                console.log('🚀 ✅ STARTING POLLING - Feedback is incomplete');
                setIsPolling(true);
              } else {
                console.log('✅ All feedback already complete - no polling needed');
              }
            } catch (err) {
              // If feedback status check fails, just start polling to be safe
              console.log('⚠️ Feedback status check failed, starting polling anyway:', err);
              setIsPolling(true);
            }
          } else {
            console.log('ℹ️ No submission yet (attempt 1) - no polling needed');
          }
        }
      }

      // Clear any previous connection errors if we successfully loaded
      setError(null);
      // Set loading to false only on successful load
      setLoading(false);

    } catch (error) {
      console.error('Failed to load module content:', error);
      setError(error);
      setLoading(false); // Only set loading false when actually erroring
    }
    // NOTE: No finally block - we control loading state explicitly
  }, [moduleId, initialTab, loadFeedbackForAnswers, checkFeedbackStatus]);

  // Scroll to specific question
  const scrollToQuestion = (questionId) => {
    const element = document.getElementById(`feedback-question-${questionId}`);
    if (element) {
      element.focus({ preventScroll: true });
      element.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });
    }
  };

  // Main effect to load module on mount
  useEffect(() => {
    // Check if student has valid access
    const accessData = sessionStorage.getItem('student_module_access');
    if (!accessData) {
      router.push('/join');
      return;
    }

    let access;
    try { access = JSON.parse(accessData); } catch {
      router.replace('/join');
      return;
    }
    if (!access || String(access.moduleId) !== String(moduleId) ||
        !auth.hasStudentSession(moduleId, access.studentId)) {
      router.push('/join');
      return;
    }

    setModuleAccess(access);
    loadModuleContent(access);
  }, [moduleId, router, loadModuleContent]);

  // Check consent after module data is loaded
  useEffect(() => {
    if (moduleAccess && moduleData && !consentChecked) {
      // If module doesn't require consent, skip the check entirely
      if (moduleData.consent_required === false) {
        console.log('✅ Module does not require consent, skipping modal');
        setConsentChecked(true);
        return;
      }

      // If consent was already submitted in this session, skip the check
      if (moduleAccess.consentSubmitted) {
        console.log('✅ Consent already submitted in this session, skipping modal');
        setConsentChecked(true);
        return;
      }

      // Check localStorage first (fastest check)
      const consentKey = `consent_${moduleId}_${moduleAccess.studentId}`;
      const storedConsent = localStorage.getItem(consentKey);
      if (storedConsent === 'true') {
        console.log('✅ Consent found in localStorage, skipping modal');
        setConsentChecked(true);
        return;
      }

      // If not found locally, check with API to verify database state
      console.log('🔍 Checking consent status from API...');
      checkConsentStatus(moduleAccess);
    }
  }, [moduleAccess, moduleData, consentChecked, checkConsentStatus, moduleId]);

  // Store latest callback refs to avoid stale closures
  const checkFeedbackStatusRef = useRef(checkFeedbackStatus);
  const loadFeedbackForAnswersRef = useRef(loadFeedbackForAnswers);
  const lastFeedbackCountRef = useRef(0);
  // Track which attempt we've already done the feedback-tab setup for so we
  // don't fire 3 API calls every time the student clicks the Feedback tab.
  const feedbackSetupAttemptRef = useRef(null);
  // Last feedback_ready count seen by the polling fallback, keyed per attempt.
  // Reloading the full feedback payload on every poll tick regardless of
  // whether anything finished just adds load without helping an unprocessed
  // job finish any sooner — only reload when the ready count actually moved.
  const lastKnownReadyCountRef = useRef({ attempt: null, ready: -1 });

  // Update refs when callbacks change
  useEffect(() => {
    checkFeedbackStatusRef.current = checkFeedbackStatus;
    loadFeedbackForAnswersRef.current = loadFeedbackForAnswers;
  }, [checkFeedbackStatus, loadFeedbackForAnswers]);

  // Effect to handle feedback updates — SSE first, polling fallback
  useEffect(() => {
    if (!isPolling || !moduleAccess || !submissionStatus) {
      console.log('⏸️ Feedback monitoring paused:', { isPolling, hasAccess: !!moduleAccess, hasStatus: !!submissionStatus });
      return;
    }

    const attemptToWatch = selectedAttempt;
    let stopped = false;

    // ── SSE path ──
    if (useSSE) {
      const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';
      // EventSource can't send custom headers, so the session token goes in
      // the query string here — the backend's stream endpoint reads it via
      // a dedicated query-token auth dependency instead of Authorization.
      const sseUrl = `${API_BASE_URL}/api/ai-feedback/stream/${moduleId}?token=${encodeURIComponent(auth.getToken() || '')}&attempt=${attemptToWatch}`;

      console.log('📡 SSE connecting for feedback updates');
      const es = new EventSource(sseUrl);
      eventSourceRef.current = es;

      es.addEventListener('progress', async (e) => {
        if (stopped) return;
        try {
          const data = JSON.parse(e.data);
          console.log(`📡 SSE progress: ${data.ready}/${data.total} (${data.percentage}%)`);
          if (stopped) return;
          setFeedbackStatus(prev => ({ ...prev, ...data, feedback_ready: data.ready, total_questions: data.total, progress_percentage: data.percentage }));
          setPollCount(prev => prev + 1);
          // Reload feedback to show newly completed items
          await loadFeedbackForAnswersRef.current(moduleAccess);
        } catch (err) {
          if (!stopped) console.warn('SSE progress parse error:', err);
        }
      });

      es.addEventListener('complete', async (e) => {
        if (stopped) return;
        stopped = true; // prevent onerror from firing when we call es.close() below
        try {
          const data = JSON.parse(e.data);
          console.log(`🎉 SSE complete: ${data.ready}/${data.total}`);
          setFeedbackStatus({ ...data, all_complete: true, feedback_ready: data.ready, total_questions: data.total });
          await loadFeedbackForAnswersRef.current(moduleAccess);
          setIsPolling(false);
          setPollCount(0);
        } catch (err) {
          console.warn('SSE complete parse error:', err);
        }
        es.close();
        eventSourceRef.current = null;
      });

      es.addEventListener('timeout', (e) => {
        console.log('⏱️ SSE window ended — continuing with polling');
        stopped = true; // prevent onerror from firing when we call es.close() below
        es.close();
        eventSourceRef.current = null;
        setUseSSE(false);
      });

      es.onerror = (err) => {
        if (stopped) return;
        console.warn('⚠️ SSE error — falling back to polling', err);
        es.close();
        eventSourceRef.current = null;
        // Fall back to polling
        setUseSSE(false);
        // isPolling stays true, so the effect re-runs with useSSE=false
      };

      return () => {
        console.log('🛑 Closing SSE connection');
        stopped = true;
        es.close();
        eventSourceRef.current = null;
        setPollCount(0);
      };
    }

    // ── Polling fallback ──
    console.log(`🚀 POLLING STARTED (fallback) — attempt ${attemptToWatch}, module ${moduleId}`);

    let pollCount = 0;
    let pollStart = Date.now();
    let timeoutId = null;

    const getDelay = () => {
      const elapsed = Date.now() - pollStart;
      if (elapsed < 30000) return 2000;
      if (elapsed < 150000) return 5000;
      if (elapsed < 360000) return 10000;
      return 30000; // Long-running jobs remain monitored without frequent requests.
    };

    const doPoll = async () => {
      if (stopped) return;
      pollCount++;
      setPollCount(pollCount);


      try {
        const allComplete = await checkFeedbackStatusRef.current(moduleAccess, attemptToWatch);

        if (allComplete) {
          console.log('🎉 ALL FEEDBACK COMPLETE!');
          setIsPolling(false);
          setPollCount(0);
          return;
        }
      } catch (error) {
        console.log(`⚠️ Poll #${pollCount} failed (will retry):`, error.message);
      }

      const delay = getDelay();
      console.log(`⏳ Poll #${pollCount} done — next in ${delay / 1000}s`);
      timeoutId = setTimeout(doPoll, delay);
    };

    doPoll();

    return () => {
      console.log('🛑 STOPPING POLLING');
      stopped = true;
      if (timeoutId) clearTimeout(timeoutId);
      setPollCount(0);
    };
  }, [isPolling, moduleAccess, submissionStatus, moduleId, useSSE, selectedAttempt]); // useSSE added to re-run on fallback

  const handleStartTest = () => {
    router.push(`/student/test/${moduleId}`);
  };

  const handleStartMastery = () => {
    router.push(`/student/mastery/${moduleId}`);
  };

  const isMasteryEnabled = moduleData?.assignment_config?.features?.mastery_learning?.enabled ?? false;
  const isTestEnabled = moduleData?.assignment_config?.features?.multiple_attempts?.enabled ?? true;

  // Load mastery progress when mastery is enabled and student is identified
  const masteryEnabled = moduleData?.assignment_config?.features?.mastery_learning?.enabled ?? false;
  useEffect(() => {
    if (!masteryEnabled || !moduleAccess?.studentId || !moduleId) return;
    const load = async () => {
      setMasteryLoading(true);
      try {
        const res = await apiClient.get(
          `/api/student/modules/${moduleId}/mastery/state?student_id=${encodeURIComponent(moduleAccess.studentId)}`
        );
        setMasteryState(res?.data || res || null);
      } catch {
        // Mastery not started yet or backend not ready — fail silently
      } finally {
        setMasteryLoading(false);
      }
    };
    load();
  }, [masteryEnabled, moduleAccess?.studentId, moduleId]);

  const handleManualCleanup = async () => {
    if (!moduleAccess) return;

    setCleaningUp(true);
    try {
      console.log('🧹 Manual cleanup triggered...');
      const response = await apiClient.post(
        `/api/student/modules/${moduleId}/cleanup-feedback?student_id=${encodeURIComponent(moduleAccess.studentId)}`
      );

      const result = response?.data || response || {};
      console.log('✅ Cleanup completed:', result);
      console.log(`   - Marked ${result.marked_failed || 0} as failed`);
      console.log(`   - Created ${result.created_placeholders || 0} placeholder rows`);
      console.log(`   - Total fixed: ${result.total_fixed || 0}`);

      // Reload feedback to show retry buttons
      await loadFeedbackForAnswers(moduleAccess);

      // Stop polling/SSE if active
      setIsPolling(false);
      if (eventSourceRef.current) {
        eventSourceRef.current.close();
        eventSourceRef.current = null;
      }

      // Show alert with results
      if (result.total_fixed > 0) {
        alert(`Found ${result.total_fixed} feedback generation failures. Use "Regenerate All" button to retry them all at once.`);
      } else {
        alert('No failed feedback found. All feedback is either completed or still generating.');
      }
    } catch (error) {
      console.error('Failed to cleanup feedback:', error);
      alert('Failed to cleanup feedback. Please check the browser console for details.');
    } finally {
      setCleaningUp(false);
    }
  };

  const handleRegenerateAll = async () => {
    if (!moduleAccess || !submissionStatus) return;

    setRegeneratingAll(true);
    try {
      const currentAttempt = selectedAttempt || 1;
      console.log(`🔄 Regenerating all failed feedback for attempt ${currentAttempt}...`);

      const response = await apiClient.post(
        `/api/ai-feedback/retry/module/${moduleId}?student_id=${encodeURIComponent(moduleAccess.studentId)}&attempt=${currentAttempt}`
      );

      const result = response?.data || response || {};
      console.log('✅ Regenerate all initiated:', result);
      console.log(`   - Total answers: ${result.total_answers || 0}`);
      console.log(`   - Failed/missing feedback: ${result.answers_retried || 0}`);
      console.log(`   - Message: ${result.message || 'N/A'}`);

      if (result.success && result.answers_retried > 0) {
        alert(`${result.message || `Started regenerating ${result.answers_retried} failed/missing feedback. This may take a few minutes. The page will update automatically.`}`);

        // Reset SSE and start monitoring again
        setUseSSE(true); // Try SSE first for the new batch
        setIsPolling(true);
        setPollCount(0);
      } else if (result.success && result.answers_retried === 0) {
        alert(result.message || 'No failed feedback found to retry. All feedback is either completed or still generating.');
      } else {
        alert('No feedback needed to be retried.');
      }
    } catch (error) {
      console.error('Failed to regenerate all feedback:', error);
      const errorMsg = error.response?.data?.detail || error.message || 'Unknown error';
      alert(`Failed to regenerate feedback: ${errorMsg}. Please try again or contact support.`);
    } finally {
      setRegeneratingAll(false);
    }
  };

  const handleViewDocument = openDocument;
  const handleDownloadDocument = openDocument;

  // Don't render anything on server to prevent fetch errors during SSR
  if (!isClient) {
    return null;
  }

  if (loading) {
    return (
      <div className="min-h-screen bg-muted/50 dark:bg-card">
        {/* Header Skeleton */}
        <div className="bg-card dark:bg-muted border-b shadow-sm">
          <div className="max-w-7xl mx-auto px-4 py-6">
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
              <div className="flex items-center gap-4">
                <div className="w-12 h-12 bg-teal-600 rounded-lg flex items-center justify-center">
                  <BookOpen className="w-6 h-6 text-white animate-pulse" />
                </div>
                <div className="space-y-2 min-w-0">
                  <Skeleton className="h-7 w-64" />
                  <div className="flex items-center gap-4">
                    <Skeleton className="h-4 w-32" />
                    <Skeleton className="h-4 w-32" />
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <Skeleton className="h-10 w-32" />
                <Skeleton className="h-10 w-28" />
                <Skeleton className="h-10 w-28" />
              </div>
            </div>
          </div>
        </div>

        {/* Content Skeleton */}
        <div className="max-w-7xl mx-auto px-4 py-6 sm:px-6 lg:px-8">
          {/* Tabs Skeleton */}
          <div className="mb-6">
            <div className="flex gap-2 border-b border-border pb-2">
              {Array.from({ length: 6 }).map((_, i) => (
                <Skeleton key={i} className="h-10 w-24 rounded-lg" />
              ))}
            </div>
          </div>

          {/* Question Cards Skeleton */}
          <div className="space-y-4">
            {Array.from({ length: 3 }).map((_, i) => (
              <div key={i} className="bg-card border border-border rounded-xl p-6 shadow-sm">
                <div className="flex items-start justify-between mb-4">
                  <div className="flex items-start gap-4 flex-1">
                    <Skeleton className="w-12 h-12 rounded-lg" />
                    <div className="flex-1 space-y-3">
                      <div className="flex items-center gap-2">
                        <Skeleton className="h-6 w-24 rounded-full" />
                        <Skeleton className="h-6 w-20 rounded-full" />
                      </div>
                      <Skeleton className="h-5 w-full" />
                      <Skeleton className="h-5 w-4/5" />
                    </div>
                  </div>
                  <Skeleton className="h-10 w-32 rounded-lg" />
                </div>

                {/* Options Skeleton */}
                <div className="space-y-2 mt-4">
                  {Array.from({ length: 4 }).map((_, j) => (
                    <Skeleton key={j} className="h-12 w-full rounded-lg" />
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="min-h-screen bg-muted/50 dark:bg-card flex items-center justify-center p-4">
        <Card className="w-full max-w-md">
          <CardContent className="p-6">
            <ErrorAlert
              error={error}
              onRetry={() => {
                setError(null);
                setLoading(true);
                window.location.reload();
              }}
              className="mb-4"
            />
            <div className="text-center mt-4">
              <Button
                onClick={() => router.push('/join')}
                variant="outline"
                className="w-full"
              >
                <ArrowLeft className="w-4 h-4 mr-2" />
                Enter Access Code Again
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="border-b border-border bg-muted/70 dark:bg-card/60">
        <div className="mx-auto max-w-7xl px-4 py-6 sm:px-6 lg:px-8">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="min-w-0 flex-1">
              <p className="mb-2 text-xs text-muted-foreground">Your learning space</p>
              <h1 className="break-words text-2xl font-semibold tracking-tight text-zinc-700 dark:text-foreground sm:text-3xl">{moduleAccess?.moduleName || 'Module'}</h1>
              <p className="mt-2 break-words text-sm text-zinc-500 dark:text-muted-foreground">{moduleData?.teacher_name || moduleAccess?.teacherName || 'Instructor'}</p>
            </div>
            <Button variant="ghost" onClick={() => {
              sessionStorage.removeItem('student_module_access');
              router.push('/join');
            }} className="rounded-lg text-muted-foreground"><ArrowLeft className="mr-2 h-4 w-4" />Exit module</Button>
          </div>
          <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-2 text-xs text-muted-foreground">
            {moduleAccess?.studentId && <span>Student ID <span className="ml-1 font-mono">{maskStudentId(moduleAccess.studentId)}</span></span>}
            {moduleAccess?.accessTime && !Number.isNaN(new Date(moduleAccess.accessTime).getTime()) && <span>Joined {new Date(moduleAccess.accessTime).toLocaleDateString()}</span>}
            <span className="inline-flex items-center gap-1.5"><span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />Active</span>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main id="main-content" className="max-w-7xl mx-auto px-4 py-6 sm:px-6 lg:px-8">
        {teacherAttempt != null && activeTab !== 'feedback' && (
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2 border-b pb-4 text-sm">
            <span>Teacher feedback is available.</span>
            <Button variant="outline" onClick={() => {
              setSelectedAttempt(teacherAttempt);
              setActiveTab('feedback');
              router.replace(`/student/module/${moduleId}?tab=feedback`, { scroll: false });
            }}>View feedback</Button>
          </div>
        )}

        <Tabs value={activeTab} onValueChange={setActiveTab} className="space-y-6">
          {/* Module navigation */}
          <div className="sticky top-0 z-10 border-b border-border bg-background mb-6">
            <TabsList className="flex h-auto w-full justify-start gap-1 overflow-x-auto rounded-none bg-transparent p-0">
              <TabsTrigger
                value="assignments"
                className="flex shrink-0 items-center gap-2 whitespace-nowrap rounded-none border-b-2 border-transparent px-4 py-3 text-sm font-medium text-muted-foreground shadow-none transition-colors data-[state=active]:border-primary data-[state=active]:bg-tertiary data-[state=active]:text-tertiary-foreground data-[state=active]:shadow-none"
              >
                <HelpCircle className="w-4 h-4 flex-shrink-0" />
                <span>Test</span>
              </TabsTrigger>
              <TabsTrigger
                value="feedback"
                className="flex shrink-0 items-center gap-2 whitespace-nowrap rounded-none border-b-2 border-transparent px-4 py-3 text-sm font-medium text-muted-foreground shadow-none transition-colors data-[state=active]:border-primary data-[state=active]:bg-tertiary data-[state=active]:text-tertiary-foreground data-[state=active]:shadow-none"
              >
                <Brain className="w-4 h-4 flex-shrink-0" />
                <span>Feedback</span>
                {Object.keys(feedbackData).length > 0 && (
                  <Badge variant="secondary" className="ml-0.5 text-xs bg-card/20 text-inherit border-0 px-1.5 py-0">
                    {Object.keys(feedbackData).length}
                  </Badge>
                )}
              </TabsTrigger>
              <TabsTrigger
                value="chat"
                className="flex shrink-0 items-center gap-2 whitespace-nowrap rounded-none border-b-2 border-transparent px-4 py-3 text-sm font-medium text-muted-foreground shadow-none transition-colors data-[state=active]:border-primary data-[state=active]:bg-tertiary data-[state=active]:text-tertiary-foreground data-[state=active]:shadow-none"
              >
                <MessageSquare className="w-4 h-4 flex-shrink-0" />
                <span>Chat</span>
              </TabsTrigger>
              <TabsTrigger
                value="materials"
                className="flex shrink-0 items-center gap-2 whitespace-nowrap rounded-none border-b-2 border-transparent px-4 py-3 text-sm font-medium text-muted-foreground shadow-none transition-colors data-[state=active]:border-primary data-[state=active]:bg-tertiary data-[state=active]:text-tertiary-foreground data-[state=active]:shadow-none"
              >
                <FileText className="w-4 h-4 flex-shrink-0" />
                <span>Materials</span>
              </TabsTrigger>
              <TabsTrigger
                value="progress"
                className="flex shrink-0 items-center gap-2 whitespace-nowrap rounded-none border-b-2 border-transparent px-4 py-3 text-sm font-medium text-muted-foreground shadow-none transition-colors data-[state=active]:border-primary data-[state=active]:bg-tertiary data-[state=active]:text-tertiary-foreground data-[state=active]:shadow-none"
              >
                <CheckCircle className="w-4 h-4 flex-shrink-0" />
                <span>Progress</span>
              </TabsTrigger>
              <TabsTrigger
                value="survey"
                className="flex shrink-0 items-center gap-2 whitespace-nowrap rounded-none border-b-2 border-transparent px-4 py-3 text-sm font-medium text-muted-foreground shadow-none transition-colors data-[state=active]:border-primary data-[state=active]:bg-tertiary data-[state=active]:text-tertiary-foreground data-[state=active]:shadow-none"
              >
                <ClipboardList className="w-4 h-4 flex-shrink-0" />
                <span>Survey</span>
              </TabsTrigger>
            </TabsList>
          </div>

          {/* Test Tab */}
          <TabsContent value="assignments" className="space-y-6 data-[state=inactive]:hidden" forceMount>
            {questions.length > 0 ? (
              <>
                {Object.keys(feedbackData).length > 0 && (
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-200/70 bg-emerald-50/60 px-5 py-4 dark:border-emerald-900 dark:bg-emerald-950/20">
                    <div className="flex items-center gap-3">
                      <CheckCircle className="h-5 w-5 shrink-0 text-emerald-600 dark:text-emerald-400" />
                      <div><h2 className="text-sm font-semibold text-foreground">{submissionStatus?.all_attempts_done ? 'All attempts complete' : 'Test submitted'}</h2><p className="mt-0.5 text-xs text-muted-foreground">Review your feedback before your next step.</p></div>
                    </div>
                    <Button variant="ghost" size="sm" onClick={() => {
                      setActiveTab('feedback');
                      router.replace(`/student/module/${moduleId}?tab=feedback`, { scroll: false });
                    }} className="text-teal-700 hover:bg-teal-100/60 dark:text-teal-300 dark:hover:bg-teal-950">View feedback<ArrowRight className="ml-2 h-3.5 w-3.5" /></Button>
                  </div>
                )}

                <Card className="relative overflow-hidden border border-border/70 bg-background shadow-sm">

                  <CardHeader className="relative">
                    <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
                      <div className="flex items-start gap-4 flex-1">
                        <div className="w-11 h-11 bg-teal-50 dark:bg-teal-950/40 rounded-xl flex items-center justify-center flex-shrink-0">
                          <HelpCircle className="w-5 h-5 text-teal-700 dark:text-teal-300" />
                        </div>
                        <div className="flex-1">
                          <CardTitle className="text-xl lg:text-2xl mb-2 font-semibold text-slate-900 dark:text-foreground">
                            {moduleAccess?.moduleName} Test
                          </CardTitle>
                          <CardDescription className="text-base">
                            {questions.length} question{questions.length > 1 ? 's' : ''} • Mixed question types
                          </CardDescription>
                        </div>
                      </div>
                      <div className="flex flex-col items-start lg:items-end gap-2.5">
                        <Badge variant="outline" className="font-medium text-xs border-border bg-muted/30 text-muted-foreground px-3 py-1.5">
                          {submissionStatus?.submission_count || 0} / {submissionStatus?.max_attempts || 2} attempts used
                        </Badge>
                        <div className="w-full lg:w-32">
                          <div className="bg-muted rounded-full h-2.5 overflow-hidden">
                            <div
                              className="bg-teal-600 h-2.5 rounded-full transition-all duration-500 ease-out"
                              style={{
                                width: `${submissionStatus ? ((submissionStatus.submission_count || 0) / (submissionStatus.max_attempts || 2)) * 100 : 0}%`
                              }}
                            ></div>
                          </div>
                        </div>
                      </div>
                    </div>
                  </CardHeader>
                  <CardContent>
                    <div className="space-y-4">
                      <div className="grid grid-cols-1 md:grid-cols-3 gap-3 text-sm">
                        {questionTypeCounts.map(item => (
                          <div key={item.type} className="flex items-center gap-2">
                            <div className={`w-2 h-2 ${item.color} rounded-full`}></div>
                            <span>{item.count} {item.label}</span>
                          </div>
                        ))}
                      </div>

                      {moduleData?.instructions && (
                        <div className="bg-teal-50 dark:bg-teal-950/20 p-4 rounded-lg border border-teal-200 dark:border-teal-800">
                          <h4 className="font-medium text-tertiary-foreground mb-2">Instructions</h4>
                          <p className="text-sm text-teal-700 dark:text-teal-300">{moduleData.instructions}</p>
                        </div>
                      )}

                      <div className="flex flex-wrap items-center justify-between gap-4 border-t border-border/60 pt-5">
                        <div className="text-sm text-gray-600 dark:text-muted-foreground">
                          {(() => {
                            const hasFeedback = Object.keys(feedbackData).length > 0;
                            const allAttemptsDone = submissionStatus?.all_attempts_done || false;
                            const currentAttempt = submissionStatus?.current_attempt || 1;

                            if (allAttemptsDone) {
                              return "All attempts completed. Review your feedback to learn and improve.";
                            } else if (currentAttempt > 1) {
                              // If current attempt is 2+, Attempt 1 is complete
                              return feedbackWithheld
                                ? `Attempt ${currentAttempt - 1} complete! You can start Attempt ${currentAttempt}.`
                                : `Attempt ${currentAttempt - 1} complete! Review feedback and start Attempt ${currentAttempt}.`;
                            } else {
                              return "Ready to start the test.";
                            }
                          })()}
                        </div>
                        {(() => {
                          const allAttemptsDone = submissionStatus?.all_attempts_done || false;

                          // Don't show button if all attempts are done
                          if (allAttemptsDone) {
                            return null;
                          }

                          // Don't show button if feedback is being generated
                          if (isPolling && !feedbackWithheld) {
                            return (
                              <div className="flex items-center gap-2 text-sm text-teal-600 dark:text-teal-300">
                                <div className="animate-spin rounded-full h-4 w-4 border-b-2 border-teal-600"></div>
                                <span>Feedback is being generated...</span>
                              </div>
                            );
                          }

                          return (
                            <div className="flex flex-wrap gap-2">
                              {isTestEnabled && (
                                <Button
                                  onClick={() => handleStartTest()}
                                  className={(() => {
                                    const currentAttempt = submissionStatus?.current_attempt || 1;
                                    return currentAttempt > 1
                                      ? "bg-primary hover:bg-primary/90 text-primary-foreground"
                                      : "bg-primary hover:bg-primary/90 text-primary-foreground";
                                  })()}
                                  size="lg"
                                >
                                  {(() => {
                                    const currentAttempt = submissionStatus?.current_attempt || 1;
                                    if (currentAttempt > 1) {
                                      return (
                                        <>
                                          <Target className="w-4 h-4 mr-2" />
                                          Start Attempt {currentAttempt}
                                        </>
                                      );
                                    }
                                    return (
                                      <>
                                        <Play className="w-4 h-4 mr-2" />
                                        Start Test
                                      </>
                                    );
                                  })()}
                                </Button>
                              )}
                              {isMasteryEnabled && (
                                <Button
                                  onClick={() => handleStartMastery()}
                                  size="lg"
                                  className="bg-teal-700 hover:bg-primary text-primary-foreground"
                                >
                                  <Target className="w-4 h-4 mr-2" />
                                  Start Mastery Practice
                                </Button>
                              )}
                            </div>
                          );
                        })()}
                      </div>
                    </div>
                  </CardContent>
                </Card>
                {!surveySubmitted && submissionStatus?.submission_count > 0 && (
                  <div className="flex flex-wrap items-center justify-between gap-3 px-1 py-2 text-sm">
                    <div className="flex items-center gap-2 text-muted-foreground"><ClipboardList className="h-4 w-4" /><span>Share your learning experience{surveyRequired ? ' · Required survey' : ''}</span></div>
                    <Button variant="outline" size="sm" className="rounded-lg border-border text-foreground shadow-none" onClick={() => {
                      setActiveTab('survey');
                      router.replace(`/student/module/${moduleId}?tab=survey`, { scroll: false });
                    }}>Complete survey</Button>
                  </div>
                )}
              </>
            ) : (
              <Card className="text-center py-12">
                <CardContent>
                  <HelpCircle className="w-12 h-12 text-gray-400 mx-auto mb-4" />
                  <h3 className="text-lg font-medium text-gray-900 dark:text-foreground mb-2">
                    No Test Available
                  </h3>
                  <p className="text-gray-600 dark:text-muted-foreground">
                    Your instructor has not posted the test yet. Check back later!
                  </p>
                </CardContent>
              </Card>
            )}
          </TabsContent>

          {/* Feedback Tab */}
          <TabsContent value="feedback" className="space-y-6 data-[state=inactive]:hidden" forceMount>
            {feedbackWithheld ? (
              <Card>
                <CardContent className="space-y-4 pt-6">
                  <p>AI feedback will be available after your final submission, subject to teacher review.</p>
                  <Button onClick={() => router.push(`/student/module/${moduleId}?tab=assignments`)}>Back to assignments</Button>
                </CardContent>
              </Card>
            ) : <>


            {/* ── Mastery Learning Progress Card ── */}
            {isMasteryEnabled && (
              <Card className="border border-teal-200 dark:border-teal-800  bg-teal-50  dark:bg-teal-950/20 ">
                <CardContent className="p-5">
                  <div className="flex items-center justify-between mb-3">
                    <div className="flex items-center gap-2">
                      <Target className="w-5 h-5 text-teal-600 dark:text-teal-300" />
                      <h3 className="font-semibold text-tertiary-foreground">Mastery Learning</h3>
                    </div>
                    <Button
                      onClick={() => handleStartMastery()}
                      size="sm"
                      className="bg-teal-700 hover:bg-primary text-primary-foreground"
                    >
                      <Target className="w-4 h-4 mr-1" />
                      {masteryState?.progress?.all_mastered ? 'Review' : 'Practice'}
                    </Button>
                  </div>

                  {masteryLoading ? (
                    <div className="flex items-center gap-2 text-sm text-muted-foreground">
                      <div className="animate-spin rounded-full h-3 w-3 border-b-2 border-teal-500" />
                      Loading progress...
                    </div>
                  ) : masteryState ? (
                    <div className="space-y-3">
                      {/* Progress bar */}
                      <div className="space-y-1">
                        <div className="flex items-center justify-between text-sm">
                          <span className="text-gray-600 dark:text-muted-foreground">
                            {masteryState.progress?.mastered ?? 0} / {masteryState.progress?.total ?? 0} questions mastered
                          </span>
                          <span className="font-semibold text-teal-700 dark:text-teal-300">
                            {masteryState.progress?.total > 0
                              ? Math.round((masteryState.progress.mastered / masteryState.progress.total) * 100)
                              : 0}%
                          </span>
                        </div>
                        <div className="w-full h-2 bg-primary/10 rounded-full overflow-hidden">
                          <div
                            className="h-full bg-teal-500 rounded-full transition-all"
                            style={{
                              width: masteryState.progress?.total > 0
                                ? `${(masteryState.progress.mastered / masteryState.progress.total) * 100}%`
                                : '0%'
                            }}
                          />
                        </div>
                      </div>

                      {/* Per-question dots */}
                      {masteryState.queue?.length > 0 && (
                        <div className="flex flex-wrap gap-1.5 pt-1">
                          {masteryState.queue.map((entry, i) => (
                            <div
                              key={entry.question_id}
                              title={`Q${i + 1}: streak ${entry.streak_count}/${masteryState.streak_required}`}
                              className={`w-7 h-7 rounded-lg flex items-center justify-center text-xs font-semibold border transition-all ${
                                entry.is_mastered
                                  ? 'bg-teal-100 border-teal-400 text-teal-700 dark:bg-teal-900/40 dark:border-teal-600 dark:text-teal-300'
                                  : entry.streak_count > 0
                                  ? 'bg-amber-50 border-amber-300 text-amber-700 dark:bg-amber-900/20 dark:border-amber-600 dark:text-amber-300'
                                  : 'bg-muted border-border text-gray-500 dark:text-muted-foreground'
                              }`}
                            >
                              {entry.is_mastered ? '✓' : entry.streak_count > 0 ? entry.streak_count : i + 1}
                            </div>
                          ))}
                        </div>
                      )}

                      {masteryState.progress?.all_mastered && (
                        <div className="flex items-center gap-2 text-sm font-medium text-teal-700 dark:text-teal-300">
                          <CheckCircle className="w-4 h-4" />
                          All questions mastered!
                        </div>
                      )}
                    </div>
                  ) : (
                    <p className="text-sm text-gray-500 dark:text-muted-foreground">
                      You haven&apos;t started mastery practice yet. Click <strong>Practice</strong> to begin.
                    </p>
                  )}
                </CardContent>
              </Card>
            )}

            {/* Show beautiful loading banner when actively generating feedback */}
            {isPolling && feedbackStatus && (
              <FeedbackGeneratingBanner
                feedbackStatus={feedbackStatus}
                pollCount={pollCount}
              />
            )}

            {isPolling && Object.keys(feedbackData).length === 0 ? (
              <Card>
                <CardContent>
                  <AllQuestionsLoader totalQuestions={feedbackStatus?.total_questions || 10} />
                </CardContent>
              </Card>
            ) : Object.keys(feedbackData).length > 0 || (finalSubmitted && selectedAttempt === finalAttempt) ? (
              <>
                {/* Attempt selector */}
                {visibleAttempts.length > 1 && (
                    <div className="mb-4 flex flex-wrap items-center gap-3" role="group" aria-label="View attempt">
                      <span className="text-sm font-medium text-gray-700 dark:text-foreground">View Attempt</span>
                      <div className="flex flex-wrap gap-2">
                        {visibleAttempts.map(attemptNum => (
                          <Button
                            key={attemptNum}
                            onClick={() => setSelectedAttempt(Number(attemptNum))}
                            variant={selectedAttempt === Number(attemptNum) ? "default" : "outline"}
                            size="sm"
                            aria-pressed={selectedAttempt === Number(attemptNum)}
                            className={selectedAttempt === Number(attemptNum) ? "bg-primary text-primary-foreground hover:bg-primary/90" : ""}
                          >
                            Attempt {attemptNum}
                          </Button>
                        ))}
                      </div>
                    </div>
                )}

                {feedbackStats.released > 0 ? (
                  <AttemptSummary attempt={selectedAttempt} stats={feedbackStats} />
                ) : selectedAttempt === finalAttempt && (
                  <Card className="border-primary/30 bg-tertiary">
                    <CardContent className="flex flex-col items-center gap-4 px-5 py-5 text-center sm:p-8">
                      <div className="flex size-20 items-center justify-center rounded-full bg-primary/10">
                        <User aria-hidden="true" className="size-10 text-primary" />
                      </div>
                      <div>
                        <h2 className="mb-2 text-2xl font-bold text-tertiary-foreground">Final attempt results</h2>
                        <p className="text-tertiary-foreground">Your submission is saved. Results will appear here as they’re released.</p>
                      </div>
                    </CardContent>
                  </Card>
                )}

                    {/* Show regenerate all button if there are failed feedback */}
                    {(() => {
                      const { failed: failedCount, retrying: retryingCount } = feedbackCounts(feedbackStatus, selectedAttempt);
                      if (retryingCount > 0) {
                        return (
                          <div role="status" className="mt-4 rounded-lg border border-teal-200 bg-teal-50 p-4 text-teal-900 dark:border-teal-800 dark:bg-teal-950/20 dark:text-teal-100">
                            <p className="font-medium">Retrying automatically ({retryingCount})</p>
                            <p className="mt-1 text-sm">Your answers are saved. We’re trying again to generate your feedback.</p>
                          </div>
                        );
                      }
                      if (failedCount === 0) return null;

                      return (
                        <div className="mt-4 p-4 bg-red-50 dark:bg-red-950/20 border border-red-200 dark:border-red-800 rounded-lg">
                          <div className="flex items-center justify-between">
                            <div className="flex-1">
                              <p className="font-medium text-red-900 dark:text-red-100">
                                {failedCount} feedback generation{failedCount > 1 ? 's' : ''} failed
                              </p>
                              <p className="text-sm text-red-700 dark:text-red-300 mt-1">
                                Automatic generation could not finish. Your answers are saved; you can retry the failed feedback.
                              </p>
                            </div>
                            <Button
                              onClick={handleRegenerateAll}
                              disabled={regeneratingAll}
                              size="sm"
                              variant="destructive"
                            >
                              {regeneratingAll ? (
                                <>
                                  <div className="animate-spin rounded-full h-4 w-4 border-b border-white mr-2"></div>
                                  Regenerating...
                                </>
                              ) : (
                                <>
                                  <RefreshCw className="mr-2 h-4 w-4" />
                                  Regenerate All ({failedCount})
                                </>
                              )}
                            </Button>
                          </div>
                        </div>
                      );
                    })()}

                {selectedAttempt < finalAttempt && selectedAttempt === latestSubmission(submissionStatus)
                  && submissionStatus?.can_submit_again && (
                    <div className="flex flex-wrap gap-3">
                      {isTestEnabled && <Button variant="outline" disabled={isPolling}
                        onClick={() => router.push(`/student/test/${moduleId}`)}>
                        Start Attempt {selectedAttempt + 1}
                      </Button>}
                      {isMasteryEnabled && <Button variant="outline" disabled={isPolling}
                        onClick={handleStartMastery}>Mastery Practice</Button>}
                    </div>
                  )}

                {/* Released question results with navigation */}
                {(() => {
                  const maxAttempts = submissionStatus?.max_attempts || 2;
                  const isFinalAttempt = selectedAttempt >= maxAttempts;
                  const hasReleasedResults = Object.values(feedbackData).some(f => f.teacher_grade || (f.released === true && f.generation_status === 'completed'));

                  // Accept released AI results as well as released teacher grades.
                  if (isFinalAttempt && !hasReleasedResults) {
                    return null;
                  }

                  return (
                <div className="grid grid-cols-1 lg:grid-cols-[7.5rem_minmax(0,1fr)] gap-6">
                  {/* Question Navigation Sidebar */}
                  <nav aria-label="Question navigation" className="lg:sticky lg:top-6 lg:self-start">
                    <p className="mb-2 text-xs font-medium uppercase tracking-wider text-muted-foreground">Questions</p>
                    <div className="grid grid-cols-8 sm:grid-cols-12 lg:grid-cols-3 gap-1.5">
                      {questions.map((q, index) => {
                        const status = questionStatus(feedbackData[q.id], answeredQuestions[q.id]);
                        return (
                          <button key={q.id} type="button" aria-label={`Go to question ${index + 1}: ${STATUS_STYLES[status].label}`} title={STATUS_STYLES[status].label}
                            onClick={() => scrollToQuestion(q.id)}
                            className="relative h-9 rounded-md border border-border bg-background text-sm font-medium tabular-nums hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
                            {index + 1}
                            <StatusDot status={status} className="absolute right-1 top-1 h-1.5 w-1.5" />
                          </button>
                        );
                      })}
                    </div>
                  </nav>

                  {/* All Questions Feedback (Scrollable) */}
                  <div className="min-w-0 space-y-6">
                    {questions.map((question, index) => {
                      const feedback = feedbackData[question.id];
                      const isAnswered = answeredQuestions[question.id];
                      const status = questionStatus(feedback, isAnswered);

                      return (
                        <Card
                          key={question.id}
                          id={`feedback-question-${question.id}`}
                          tabIndex={-1}
                          aria-label={`Question ${index + 1}`}
                          className="overflow-hidden border-border shadow-none scroll-mt-6 gap-0 py-0 focus-visible:ring-2 focus-visible:ring-ring"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border bg-muted/50 px-4 py-3 sm:px-6 dark:bg-muted/30">
                            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                              <span className="text-sm font-semibold">
                                Question {index + 1} <span className="font-normal text-muted-foreground">of {questions.length}</span>
                              </span>
                              <QuestionStatusBadge status={status} />
                              {feedback?.teacher_grade && <span className="text-sm text-muted-foreground">· Teacher graded</span>}
                            </div>
                            {feedback && isAnswered && <ScoreBreakdown feedback={feedback} questionNumber={index + 1} />}
                          </div>
                          <CardHeader className="px-4 pt-4 pb-4 sm:px-6">
                            <div className="flex items-start justify-between gap-4">
                              <div className="flex-1">
                                <MathText embedLinks className="text-lg font-medium text-gray-900 dark:text-foreground leading-relaxed whitespace-pre-wrap">
                                  {question.text}
                                </MathText>
                                {question.image_url && (
                                  <div className="mt-3">
                                    {/* eslint-disable-next-line @next/next/no-img-element */}
                                    <img
                                      src={question.image_url}
                                      alt={`Visual content for Question ${index + 1}: ${question.question_text?.substring(0, 100)}${question.question_text?.length > 100 ? '...' : ''}`}
                                      className="max-w-full h-auto rounded-lg border border-border "
                                      loading="lazy"
                                    />
                                  </div>
                                )}
                              </div>
                            </div>
                          </CardHeader>
                          <CardContent className="space-y-4 px-4 pb-4 sm:px-6 sm:pb-6">
                            {/* Show generation status indicator ONLY for truly failed states */}
                            {/* IMPORTANT: Only show if feedback EXISTS AND is explicitly failed/timeout */}
                            {/* Don't show if feedback doesn't exist - that's just pending, not failed */}
                            {feedback &&
                             feedback.generation_status &&
                             (feedback.generation_status === 'failed' || feedback.generation_status === 'timeout') &&
                             feedback.can_retry &&
                             selectedAttempt < (submissionStatus?.max_attempts || 2) && (
                              <FeedbackStatusIndicator
                                answerId={feedback.answer_id}
                                hasFeedback={false}
                                initialStatus={feedback.generation_status}
                                onFeedbackComplete={async () => {
                                  // Reload feedback when generation completes
                                  if (moduleAccess) {
                                    await loadFeedbackForAnswers(moduleAccess);
                                  }
                                }}
                              />
                            )}

                            {/* IMPORTANT: Show feedback as soon as it's ready, even if still polling for other questions */}
                            {/* Only show loader if feedback is genuinely not ready yet (pending/generating/missing) */}
                            {!isAnswered ? (
                              <div className="bg-muted/50 dark:bg-muted p-6 rounded-lg text-center">
                                <AlertCircle className="w-12 h-12 text-gray-400 mx-auto mb-3" />
                                <p className="text-gray-600 dark:text-muted-foreground font-medium">
                                  No answer provided for this question
                                </p>
                                <p className="text-sm text-gray-500 dark:text-muted-foreground mt-1">
                                  You did not submit an answer for this question in your attempt.
                                </p>
                              </div>
                            ) : selectedAttempt >= (submissionStatus?.max_attempts || 2) && !feedback ? (
                              <p className="text-sm text-muted-foreground">Feedback will appear here when released.</p>
                            ) : feedback && (
                              feedback.generation_status === 'completed' ||
                              feedback.explanation ||
                              feedback.is_correct !== undefined ||
                              feedback.correctness_score !== undefined
                            ) ? (
                              <div className={hasWrittenFeedback(feedback)
                                ? "grid gap-4 xl:grid-cols-[minmax(0,4fr)_minmax(0,5fr)] xl:items-start"
                                : "space-y-4"}>
                                <div className="min-w-0 space-y-4">
                                  <AnswerComparison question={question} feedback={feedback} />
                                </div>

                                {hasWrittenFeedback(feedback) && (
                                <FeedbackPanel feedback={feedback}>
                                {isChatbotEnabled && feedback?.id && feedback.teacher_grade?.feedback_text == null && feedback.generation_status === 'completed' && !feedback.fallback && feedback.explanation?.trim() && (
                                  <Button type="button" variant="outline" className="w-full" disabled={feedbackChat?.feedbackId === feedback.id} onClick={() => {
                                    setFeedbackChat({
                                      id: `${question.id}-${selectedAttempt}-${++feedbackRequestSequence.current}`,
                                      feedbackId: feedback.id,
                                      question: question.text,
                                      attempt: selectedAttempt,
                                      answer: feedback.answer_text || feedback.student_answer || feedback.selected_options || feedback.selected_option || null,
                                      options: feedback.available_options,
                                      explanation: feedback.explanation,
                                      strengths: feedback.strengths,
                                      weaknesses: feedback.weaknesses,
                                      suggestion: feedback.improvement_hint,
                                      concept: feedback.concept_explanation,
                                      score: feedback.correctness_score,
                                      teacherFeedback: feedback.teacher_grade?.feedback_text,
                                    });
                                    setActiveTab('chat');
                                  }}>Discuss this feedback</Button>
                                )}

                                {/* Feedback Critique Component - Allow students to rate AI feedback */}
                                {feedback && feedback.id && !feedback.teacher_grade && moduleAccess?.studentId && question.allow_critique === true && (
                                  <FeedbackCritique
                                    feedbackId={feedback.id}
                                    studentId={moduleAccess.studentId}
                                    onSubmitSuccess={(critique) => {
                                      console.log('Feedback critique submitted:', critique);
                                    }}
                                  />
                                )}
                                </FeedbackPanel>
                                )}
                              </div>
                            ) : (
                              // Check if feedback is truly not ready yet vs failed
                              (() => {
                                // If no feedback exists at all, show loader
                                if (!feedback) {
                                  return (
                                    <QuestionFeedbackLoader
                                      questionNumber={index + 1}
                                      isAnswered={isAnswered}
                                    />
                                  );
                                }

                                // If feedback exists but is pending/generating, show loader
                                if (feedback.generation_status === 'pending' || feedback.generation_status === 'generating') {
                                  return (
                                    <QuestionFeedbackLoader
                                      questionNumber={index + 1}
                                      isAnswered={isAnswered}
                                    />
                                  );
                                }

                                // If failed/timeout, FeedbackStatusIndicator shows above (return nothing)
                                if (feedback.generation_status === 'failed' || feedback.generation_status === 'timeout') {
                                  return null;
                                }

                                // Unknown state - show debug info
                                return (
                                  <div className="bg-yellow-50 dark:bg-yellow-950/20 border border-yellow-200 dark:border-yellow-800 rounded-lg p-6 text-center">
                                    <AlertCircle className="w-12 h-12 text-yellow-500 mx-auto mb-3" />
                                    <p className="text-yellow-900 dark:text-yellow-100 font-medium">
                                      Feedback exists but in unexpected state
                                    </p>
                                    <p className="text-sm text-yellow-700 dark:text-yellow-300 mt-1">
                                      Status: {feedback.generation_status || 'not set'}<br />
                                      Has explanation: {feedback.explanation ? 'yes' : 'no'}<br />
                                      Please refresh the page.
                                    </p>
                                  </div>
                                );
                              })()
                            )}
                          </CardContent>
                        </Card>
                      );
                    })}
                  </div>
                </div>
              );
            })()}
              </>
            ) : (
              <Card className="text-center py-12">
                <CardContent>
                  <Brain className="w-12 h-12 text-gray-400 mx-auto mb-4" />
                  <h3 className="text-lg font-medium text-gray-900 dark:text-foreground mb-2">
                    No Feedback Yet
                  </h3>
                  <p className="text-gray-600 dark:text-muted-foreground mb-4">
                    Complete the test to receive AI feedback on your answers.
                  </p>
                  <div className="flex flex-wrap gap-2 justify-center">
                    {isTestEnabled && (
                      <Button onClick={() => handleStartTest()} className="bg-teal-700 hover:bg-primary text-primary-foreground">
                        Start Test
                      </Button>
                    )}
                    {isMasteryEnabled && (
                      <Button onClick={() => handleStartMastery()} className="bg-teal-700 hover:bg-primary text-primary-foreground">
                        <Target className="w-4 h-4 mr-2" />
                        Start Mastery Practice
                      </Button>
                    )}
                  </div>
                </CardContent>
              </Card>
            )}
            </>}
          </TabsContent>

          {/* Chat Tab */}
          <TabsContent value="chat" className="space-y-6 data-[state=inactive]:hidden" forceMount>
            {isChatbotEnabled ? (
              <ChatTab active={activeTab === 'chat'} moduleId={moduleId} moduleAccess={moduleAccess} feedbackContext={feedbackChat} onContextSent={(requestId) => setFeedbackChat(current => current?.id === requestId ? null : current)} />
            ) : (
              <Card className="relative overflow-hidden border border-amber-200 dark:border-amber-800 shadow-sm">
                <div className="absolute inset-0  bg-amber-50   dark:bg-amber-950/30  "></div>

                <CardContent className="relative py-16 px-6">
                  <div className="text-center max-w-sm mx-auto">
                    <div className="w-20 h-20  bg-amber-500  rounded-2xl flex items-center justify-center mx-auto mb-6 shadow-sm ring-4 ring-amber-500/20">
                      <MessageSquare className="w-10 h-10 text-white" />
                    </div>
                    <h3 className="text-2xl font-bold text-amber-900 dark:text-amber-100 mb-3">
                      AI Chatbot Not Available
                    </h3>
                    <p className="text-amber-700 dark:text-amber-300 mb-2 text-base leading-relaxed">
                      Your instructor has not enabled the AI chatbot for this module.
                    </p>
                    <p className="text-sm text-amber-600/80 dark:text-amber-400/80">
                      Use the other tabs to access your test, feedback, and materials.
                    </p>
                  </div>
                </CardContent>
              </Card>
            )}
          </TabsContent>

          {/* Materials Tab */}
          <TabsContent value="materials" className="space-y-6 data-[state=inactive]:hidden" forceMount>
            {(() => {
              const visibleDocs = documents.filter((doc) => !doc.file_name.toLowerCase().includes('testbank'));
              const getFileTypeStyle = (fileType) => {
                const ft = (fileType || '').toLowerCase();
                if (ft === 'pdf') return { badge: 'bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-300 border-red-200 dark:border-red-800', accent: 'bg-red-500 ' };
                if (ft === 'pptx' || ft === 'ppt') return { badge: 'bg-orange-100 text-orange-700 dark:bg-orange-900/30 dark:text-orange-300 border-orange-200 dark:border-orange-800', accent: 'bg-orange-500 ' };
                if (ft === 'docx' || ft === 'doc') return { badge: 'bg-teal-100 text-teal-700 dark:bg-teal-900/30 dark:text-teal-300 border-teal-200 dark:border-teal-800', accent: 'bg-teal-500 ' };
                return { badge: 'bg-muted text-gray-700 dark:text-foreground border-border ', accent: 'bg-gray-500 ' };
              };
              return (
                <>
                  {/* Section header */}
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-3">
                      <div className="w-10 h-10  bg-amber-500  rounded-xl flex items-center justify-center shadow-md">
                        <FileText className="w-5 h-5 text-white" />
                      </div>
                      <div>
                        <h2 className="text-lg font-bold text-slate-900 dark:text-foreground">Course Materials</h2>
                        <p className="text-sm text-slate-500 dark:text-muted-foreground">{visibleDocs.length} file{visibleDocs.length !== 1 ? 's' : ''} available</p>
                      </div>
                    </div>
                  </div>

                  {visibleDocs.length > 0 ? (
                    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
                      {visibleDocs.map((doc) => {
                        const { badge, accent } = getFileTypeStyle(doc.file_type);
                        return (
                          <Card key={doc.id} className="relative overflow-hidden hover:shadow-sm transition-all duration-200 border border-border ">
                            <div className={`absolute top-0 left-0 w-full h-1  ${accent}`}></div>
                            <CardHeader className="pb-3 pt-5">
                              <div className="flex items-start justify-between gap-2">
                                <CardTitle className="text-base font-semibold text-slate-900 dark:text-foreground leading-snug line-clamp-2">
                                  {doc.title}
                                </CardTitle>
                                <Badge className={`text-xs font-bold uppercase px-2 py-0.5 border flex-shrink-0 ${badge}`}>
                                  {doc.file_type}
                                </Badge>
                              </div>
                              <div className="flex items-center gap-3 text-xs text-slate-500 dark:text-muted-foreground mt-1.5">
                                <span className="flex items-center gap-1">
                                  <Calendar className="w-3 h-3" />
                                  {new Date(doc.uploaded_at).toLocaleDateString()}
                                </span>
                                {doc.slide_count && (
                                  <span className="flex items-center gap-1">
                                    <BookOpen className="w-3 h-3" />
                                    {doc.slide_count} slides
                                  </span>
                                )}
                              </div>
                            </CardHeader>
                            <CardContent className="pt-0 pb-4">
                              <div className="flex gap-2">
                                <Button
                                  onClick={() => handleViewDocument(doc)}
                                  className="flex-1 bg-primary hover:bg-primary/90 dark:bg-muted dark:hover:bg-slate-600 text-primary-foreground shadow-sm"
                                  size="sm"
                                >
                                  <Eye className="w-3.5 h-3.5 mr-1.5" />
                                  View
                                </Button>
                                <Button
                                  onClick={() => handleDownloadDocument(doc)}
                                  variant="outline"
                                  className="flex-1 border-border "
                                  size="sm"
                                >
                                  <Download className="w-3.5 h-3.5 mr-1.5" />
                                  Download
                                </Button>
                              </div>
                            </CardContent>
                          </Card>
                        );
                      })}
                    </div>
                  ) : (
                    <Card className="relative overflow-hidden border border-amber-200 dark:border-amber-800">
                      <div className="absolute inset-0  bg-amber-50  dark:bg-amber-950/20 "></div>

                      <CardContent className="relative py-16 px-6 text-center">
                        <div className="w-16 h-16  bg-amber-500  rounded-2xl flex items-center justify-center mx-auto mb-5 shadow-sm ring-4 ring-amber-500/20">
                          <FileText className="w-8 h-8 text-white" />
                        </div>
                        <h3 className="text-xl font-bold text-amber-900 dark:text-amber-100 mb-2">
                          No Materials Available
                        </h3>
                        <p className="text-amber-700 dark:text-amber-300 text-sm">
                          Your instructor has not uploaded any course materials yet.
                        </p>
                      </CardContent>
                    </Card>
                  )}
                </>
              );
            })()}
          </TabsContent>

          {/* Progress Tab */}
          <TabsContent value="progress" className="space-y-6 data-[state=inactive]:hidden" forceMount>
            <div className="space-y-5">
              {feedbackStats.released > 0 && <AttemptSummary attempt={selectedAttempt} stats={feedbackStats} />}
              {/* Test Progress Card */}
              <Card className="relative overflow-hidden border border-border shadow-sm">

                <CardHeader className="pb-3 pt-5">
                  <div className="flex items-center gap-3">
                    <div className="w-9 h-9  bg-teal-500  rounded-lg flex items-center justify-center shadow-sm">
                      <Target className="w-4 h-4 text-white" />
                    </div>
                    <CardTitle className="text-base font-bold text-slate-900 dark:text-foreground">Test Progress</CardTitle>
                  </div>
                </CardHeader>
                <CardContent>
                  <div className="space-y-4">
                    <div>
                      <div className="flex justify-between text-sm mb-2 font-medium">
                        <span className="text-slate-600 dark:text-muted-foreground">Attempts Completed</span>
                        <span className="text-slate-900 dark:text-foreground">
                          {submissionStatus?.submission_count || 0} / {submissionStatus?.max_attempts || 2}
                        </span>
                      </div>
                      <div className="w-full bg-muted rounded-full h-2.5">
                        <div
                          className=" bg-teal-500  h-2.5 rounded-full transition-all duration-500"
                          style={{
                            width: `${submissionStatus ? ((submissionStatus.submission_count || 0) / (submissionStatus.max_attempts || 2)) * 100 : 0}%`
                          }}
                        ></div>
                      </div>
                    </div>

                    {submissionStatus?.submissions && submissionStatus.submissions.length > 0 && (
                      <div className="mt-2 pt-3 border-t border-border ">
                        <h4 className="text-xs font-semibold text-slate-500 dark:text-muted-foreground uppercase tracking-wide mb-3">Submission History</h4>
                        <div className="space-y-2">
                          {submissionStatus.submissions.map((submission, idx) => (
                            <div key={idx} className="flex items-center justify-between bg-muted/50 rounded-lg px-3 py-2">
                              <span className="flex items-center gap-2 text-sm font-medium text-slate-700 dark:text-foreground">
                                <div className="w-5 h-5 bg-green-100 dark:bg-green-900/30 rounded-full flex items-center justify-center">
                                  <CheckCircle className="w-3 h-3 text-green-600 dark:text-green-400" />
                                </div>
                                Attempt {submission.attempt}
                              </span>
                              <Badge className="bg-teal-100 text-teal-700 dark:bg-teal-900/30 dark:text-teal-300 border-0 text-xs">
                                {submission.questions_count ?? submission.questions_submitted ?? 0} questions
                              </Badge>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                </CardContent>
              </Card>

            </div>
          </TabsContent>

          {/* Survey Tab */}
          <TabsContent value="survey" className="data-[state=inactive]:hidden" forceMount>
            <SurveyTab
              moduleId={moduleId}
              studentId={moduleAccess?.studentId}
              feedbackData={feedbackData}
              feedbackByAttempt={feedbackByAttempt}
              questions={questions}
            />
          </TabsContent>
        </Tabs>
      </main>

      {/* Consent Modal */}
      {showConsentModal && moduleData && moduleAccess && (
        <ModuleConsentModal
          isOpen={showConsentModal}
          moduleId={moduleId}
          moduleName={moduleData.name || moduleAccess?.moduleName}
          consentFormText={moduleData.consent_form_text}
          studentId={moduleAccess.studentId}
          onConsentSubmitted={handleConsentSubmitted}
        />
      )}
    </div>
  );
});

export default function StudentModulePage() {
  return (
    <Suspense fallback={<FullPageLoader />}>
      <StudentModuleContent />
    </Suspense>
  );
}
