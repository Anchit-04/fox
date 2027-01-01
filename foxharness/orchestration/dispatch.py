import threading
from dataclasses import asdict,dataclass
from foxharness.agent import ALL_TOOLS,run_agent
from foxharness.approval import DenyApprover,TaskApprover
from foxharness.history import History
from foxharness.media import attachments as media
from foxharness.providers.base import cancel_on
from foxharness.events import emit
from foxharness.config import routing
from foxharness.orchestration.claims import FileClaims
from foxharness.orchestration.executor_tools import EXECUTOR_TOOLS,REPORT_INSTRUCTIONS,REPORT_NUDGE,REPORT_REMINDER,ProposalBox,ReportCollector
from foxharness.orchestration.policy import Admission,PolicyRefusal,admit
from foxharness.orchestration.tasks import Lane,Report,Task,TaskStatus
from foxharness.orchestration.scope_audit import ScopeAudit
from foxharness import external


STOPPED = "stopped before it finished. Don't start it again unless the user asks"
NO_REPORT = "ended without calling report"
LAST_TEXT_CHARS = 3000


@dataclass(frozen=True)
class Finished:
  task: Task
  proposals: tuple[str, ...] = ()


class TaskInbox:
  def __init__(self):
    self._done: list[Finished] = []
    self._cond = threading.Condition()

  def put(self, finished: Finished) -> None:
    with self._cond:
      self._done.append(finished)
      self._cond.notify_all()

  def drain(self) -> list[Finished]:
    with self._cond:
      done, self._done = self._done, []
      return done

  def wait(self, timeout: float | None = None) -> list[Finished]:
    with self._cond:
      self._cond.wait_for(lambda: self._done, timeout)
      done, self._done = self._done, []
      return done


def _set_status(task: Task, to: TaskStatus, event_sink,*,report=None, error=None, model_key=None)->None:
  task.transition(to,report=report,error=error)
  emit(event_sink,"task_status_changed",{"task_id":task.id,"status":to.value,"error":error,
                                         "report":asdict(report) if report else None,"model_key":model_key,
                                         "external_session":task.external_session})

def _memory_text(task: Task)->str:
  if task.report is None:
    return f"{task.status.value}:{task.error}"
  r = task.report
  return(
    f"outcome: {r.outcome}\n"
    f"changes: {';'.join(r.changes) or 'none'}\n"
    f"validation: {r.validation}\n"
    f"blockers: {';'.join(r.blockers) or 'none'}"
  )

def _execute(task:Task,admission:Admission,model_key:str,claims:FileClaims,*,mem,event_sink,injection_queue,approver,proposals:ProposalBox,journal=None,history=None)->None:
  collector = ReportCollector()
  audit = ScopeAudit(task,event_sink)
  error = None
  final = ""
  if history is None:
    _set_status(task,TaskStatus.RUNNING,event_sink,model_key=model_key)
  try:
    with cancel_on(task.stop):
      final = run_agent(
        task.description+REPORT_INSTRUCTIONS,
        verbose = False,
        model_key = model_key,
        interactive = False,
        task_id = task.id,
        event_sink = audit.sink,
        mem = mem,
        injection_queue=injection_queue,
        mode = admission.mode,
        approver = TaskApprover(approver or DenyApprover(),task.id,task.stop),
        tools = admission.tools(ALL_TOOLS+EXECUTOR_TOOLS),
        extra_handlers= {**collector.handlers(),"ask_orchestrator":proposals.handler_for(task.id)},
        stop_when = lambda: collector.done or task.stop.is_set(),
        claims = claims,
        recorder = journal.recorder(task.id) if journal is not None and history is None else None,
        history = history,
        finish_nudge = REPORT_NUDGE,
      )
  except Exception as e:
    error = f"executor crashed: {type(e).__name__};{e}"
  audit.finish()
  if task.stop.is_set() and not collector.done:
    _set_status(task,TaskStatus.CANCELLED,event_sink,error=STOPPED)
  elif error is None and collector.done:
    _set_status(task,TaskStatus.DONE,event_sink,report=collector.report)
  else:
    _set_status(task,TaskStatus.FAILED,event_sink,error=error or _no_report(final))


def _no_report(final:str|None)->str:
  text = (final or "").strip()
  if not text:
    return NO_REPORT
  if len(text) > LAST_TEXT_CHARS:
    text = text[:LAST_TEXT_CHARS]+" [...]"
  return f"{NO_REPORT}. Its last message, unchecked:\n{text}"


def _execute_external(task:Task,admission:Admission,model_key:str,*,event_sink,follow_up:str|None=None)->None:
  audit = ScopeAudit(task,event_sink)
  if follow_up is None:
    _set_status(task,TaskStatus.RUNNING,event_sink,model_key=model_key)
  resume = task.external_session if follow_up is not None else None
  text = follow_up if resume else external.brief(task.description,task.scope)
  if follow_up is not None and not resume:
    text += f"\n\nFollow-up: {follow_up}"
  error = None
  outcome = None
  try:
    outcome = external.run(model_key,text,admission.mode,task_id=task.id,event_sink=audit.sink,resume=resume,
                           should_stop=task.stop.is_set)
  except Exception as e:
    error = f"{model_key} could not run: {type(e).__name__}: {e}"
  audit.finish()
  if outcome is not None and not outcome.signed_out:
    task.external_session = outcome.session_id or task.external_session
  if outcome is not None and outcome.signed_out:
    emit(event_sink,"model_error",{"task_id":task.id,"model_key":model_key,"kind":"auth","message":outcome.failure})
  if task.stop.is_set() and not (outcome is not None and outcome.ok):
    _set_status(task,TaskStatus.CANCELLED,event_sink,error=STOPPED)
  elif outcome is not None and outcome.ok:
    report = Report(outcome=outcome.final_text or "(no summary)",changes=sorted(audit.written),
                    validation=f"not reported separately by {model_key}; see outcome",blockers=[])
    _set_status(task,TaskStatus.DONE,event_sink,report=report)
  else:
    _set_status(task,TaskStatus.FAILED,event_sink,error=error or outcome.failure)


def stop_task(task:Task,approver)->bool:
  if task.is_terminal:
    return False
  task.stop.set()
  if approver is not None:
    approver.cancel(task.id)
  return True


def _run_one(task:Task, session_mode:str,claims:FileClaims,*,mem,event_sink,injection_queue,approver,proposals:ProposalBox,journal=None,default_model=None)->None:
  model_key= "none"
  try:
    admission = admit(task,session_mode)
    model_key = routing.pick_executor(preferred=task.model_key,fallback=default_model)
  except(PolicyRefusal,routing.RoutingError) as e:
    _set_status(task,TaskStatus.FAILED,event_sink,error = str(e))
  else:
    if external.is_external(model_key):
      _execute_external(task,admission,model_key,event_sink=event_sink)
    else:
      _execute(task,admission,model_key,claims,mem=mem,event_sink=event_sink,injection_queue=injection_queue,approver=approver,proposals=proposals,journal=journal)
  mem.append_entry(task.id,model_key,_memory_text(task),scope =task.scope,kind="task_result",task_id=task.id)

def continue_task(task:Task,message:str,session_mode:str,*,claims:FileClaims,inbox:TaskInbox,mem,journal,event_sink=None,injection_queue=None,approver=None,default_model=None,attachments:list[str]|None=None)->list[str]:
  if task.lane is Lane.WRITE:
    taken = claims.claim(task.id,task.scope)
    if taken:
      return taken
  turns = journal.turns(task.id)
  task.reopen()
  emit(event_sink,"task_reopened",{"task_id":task.id,"run":task.run})
  history = History(turns=turns,recorder=journal.recorder(task.id))
  history.add(media.human_turn(message+REPORT_REMINDER,attachments or [])[0])
  proposals = ProposalBox(event_sink)

  def run()->None:
    model_key = "none"
    try:
      admission = admit(task,session_mode)
      model_key = routing.pick_executor(preferred=task.model_key,fallback=default_model)
      if external.is_external(model_key):
        _execute_external(task,admission,model_key,event_sink=event_sink,follow_up=media.with_note(message,attachments or []))
      else:
        _execute(task,admission,model_key,claims,mem=mem,event_sink=event_sink,injection_queue=injection_queue,approver=approver,proposals=proposals,journal=journal,history=history)
    except (PolicyRefusal,routing.RoutingError) as e:
      _set_status(task,TaskStatus.FAILED,event_sink,error=str(e))
    finally:
      if not task.is_terminal:
        _set_status(task,TaskStatus.FAILED,event_sink,error="executor thread ended without a final state")
      claims.release(task.id)
      try:
        mem.append_entry(f"{task.id}-run{task.run}",model_key,_memory_text(task),scope=task.scope,kind="task_result",task_id=task.id)
      finally:
        inbox.put(Finished(task,tuple(p.text for p in proposals.drain())))

  threading.Thread(target=run,daemon=True,name=f"executor-{task.id}-run{task.run}").start()
  return []


def start_task(task:Task,session_mode:str,*,claims:FileClaims,inbox:TaskInbox,mem,event_sink=None,injection_queue=None,approver=None,journal=None,default_model=None)->list[str]:
  emit(event_sink,"task_created",{"task_id":task.id,"description":task.description,"lane":task.lane.value,"scope":task.scope})
  if task.lane is Lane.WRITE:
    taken = claims.claim(task.id,task.scope)
    if taken:
      _set_status(task,TaskStatus.FAILED,event_sink,error=f"files already claimed by a running task: {', '.join(taken)}")
      return taken
  proposals = ProposalBox(event_sink)

  def run()->None:
    try:
      _run_one(task,session_mode,claims,mem=mem,event_sink=event_sink,injection_queue=injection_queue,approver=approver,proposals=proposals,journal=journal,default_model=default_model)
    finally:
      if not task.is_terminal:
        _set_status(task,TaskStatus.FAILED,event_sink,error="executor thread ended without a final state")
      claims.release(task.id)
      inbox.put(Finished(task,tuple(p.text for p in proposals.drain())))

  threading.Thread(target=run,daemon=True).start()
  return []
