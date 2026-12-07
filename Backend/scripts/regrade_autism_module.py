"""Preview/requeue this module after deploying the grading-integrity fix.

Default is read-only. --execute requires --fixed-backend-live and writes a
private backup before atomically resetting eligible feedback and enqueueing jobs.
Instructor grades and final submit-only attempts are never changed.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import uuid

import psycopg2
from psycopg2.extras import RealDictCursor, Json
from dotenv import dotenv_values

MODULE = '710667db-f67b-4d5f-b857-376a937de917'
VERSION = '2026-12-07-input-integrity-v1'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--fixed-backend-live', action='store_true')
    parser.add_argument('--backup-dir', type=Path)
    parser.add_argument('--answer-id', help='Optional one-answer canary within this module')
    args = parser.parse_args()
    if args.execute and (not args.fixed_backend_live or not args.backup_dir):
        parser.error('--execute requires --fixed-backend-live and --backup-dir')
    cfg = dotenv_values(Path(__file__).resolve().parents[1] / '.env')
    url = os.environ.get('DATABASE_URL') or cfg.get('DATABASE_URL')
    if not url:
        parser.error('DATABASE_URL is not configured')
    connection = psycopg2.connect(url.replace('postgresql+psycopg2://','postgresql://'),
        connect_timeout=15, options='-c statement_timeout=20000 -c lock_timeout=5000')
    connection.set_session(readonly=not args.execute)
    try:
        with connection.cursor(cursor_factory=RealDictCursor) as cur:
            if args.execute:
                cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(MODULE+':regrade',))
            cur.execute('SELECT assignment_config, ai_grading_mode FROM modules WHERE id=%s',(MODULE,))
            module = cur.fetchone()
            if not module:
                raise RuntimeError('Module not found')
            config = module['assignment_config'] or {}
            max_attempts = config.get('features',{}).get('multiple_attempts',{}).get('max_attempts',2)
            # Deliberately restricted to the policy verified during this incident.
            if max_attempts != 2 or config.get('grading',{}).get('final_attempt_mode') != 'submit_only':
                raise RuntimeError('Module policy changed; review eligibility before regrading')
            cur.execute('''SELECT a.id,a.student_id,a.question_id,a.module_id,a.attempt,a.answer,
                to_jsonb(f) AS old_feedback
                FROM student_answers a JOIN ai_feedback f ON f.answer_id=a.id
                WHERE a.module_id=%s AND a.attempt=1
                AND EXISTS (SELECT 1 FROM test_submissions s WHERE s.module_id=a.module_id
                  AND s.student_id=a.student_id AND s.attempt=a.attempt
                  AND s.batch_id IS NOT DISTINCT FROM a.batch_id)
                AND (%s::uuid IS NULL OR a.id=%s::uuid)
                AND COALESCE(f.feedback_data->>'grading_version','') <> %s
                ORDER BY a.id''',(MODULE,args.answer_id,args.answer_id,VERSION))
            rows=cur.fetchall(); ids=[str(r['id']) for r in rows]
            cur.execute('SELECT count(*) AS n FROM teacher_grades WHERE module_id=%s',(MODULE,))
            teacher_count=cur.fetchone()['n']
            print(json.dumps({'module_id':MODULE,'eligible_existing_feedback':len(rows),
                'teacher_grades_preserved':teacher_count,'final_attempt_policy':'submit_only, excluded',
                'execute':args.execute}))
            if not args.execute or not ids:
                connection.rollback();return
            cur.execute("SELECT count(*) AS n FROM feedback_jobs WHERE module_id=%s AND status='processing'",(MODULE,))
            if cur.fetchone()['n']:
                raise RuntimeError('Module has active processing jobs; wait and retry')
            cur.execute('SELECT to_jsonb(j) AS row FROM feedback_jobs j WHERE answer_id=ANY(%s::uuid[])',(ids,))
            jobs=cur.fetchall()
            args.backup_dir.mkdir(parents=True,exist_ok=True,mode=0o700)
            backup=args.backup_dir/('autism-regrade-'+str(uuid.uuid4())+'.json')
            fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'w') as out:
                json.dump({'module':MODULE,'records':rows,'jobs':jobs},out,default=str)
                out.flush();os.fsync(out.fileno())
            # Preserve old job history, reusing queued rows where possible.
            for r in rows:
                aid=str(r['id'])
                digest=hashlib.sha256(json.dumps(r['answer'],sort_keys=True,default=str).encode()).hexdigest()
                cur.execute('''UPDATE ai_feedback SET generation_status='pending',generation_progress=0,
                    feedback_data=NULL,content_hash=NULL,is_correct=NULL,score=NULL,
                    points_earned=NULL,criterion_scores=NULL,confidence_level=NULL,
                    error_message=NULL,error_type=NULL,retry_count=0,can_retry=false,
                    started_at=NULL,completed_at=NULL,generation_duration=NULL
                    WHERE answer_id=%s''',(aid,))
                cur.execute("SELECT id FROM feedback_jobs WHERE answer_id=%s AND status='queued' FOR UPDATE",(aid,))
                queued=cur.fetchone()
                if queued:
                    cur.execute('''UPDATE feedback_jobs SET priority=2,content_hash=%s,retry_count=0,
                        available_at=now(),previous_feedback_json=NULL,error_message=NULL,error_category=NULL
                        WHERE id=%s''',(digest,queued['id']))
                else:
                    cur.execute('''INSERT INTO feedback_jobs
                        (id,answer_id,student_id,module_id,attempt,is_final_attempt,status,priority,
                         retry_count,max_retries,created_at,available_at,content_hash)
                        VALUES (%s,%s,%s,%s,1,false,'queued',2,0,5,now(),now(),%s)''',
                        (str(uuid.uuid4()),aid,r['student_id'],MODULE,digest))
            connection.commit()
            print(json.dumps({'queued':len(rows),'backup':str(backup)}))
    finally:
        connection.rollback();connection.close()


if __name__=='__main__':
    main()
