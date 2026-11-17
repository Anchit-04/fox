package app

import (
	"fmt"
	"strings"

	tea "charm.land/bubbletea/v2"

	"fox/tui/internal/protocol"
	"fox/tui/internal/state"
)

const endingFlash = "ending the session…"

type stopRequest struct {
	sessionID string
	taskID    string
}

func (m *Model) stopTarget() string {
	if m.activeTask != "" {
		return m.activeTask
	}
	return m.fleet.Focused()
}

func (m *Model) stopRun() tea.Cmd {
	sess := m.store.Session(m.active)
	if sess == nil || sess.Status == state.Done || sess.Status == state.Failed || sess.Status.Stopped() {
		m.flash = "nothing is running in this chat"
		return nil
	}
	req := stopRequest{sessionID: sess.ID, taskID: m.stopTarget()}
	if req.taskID != "" {
		if task := sess.Tasks[req.taskID]; task == nil || task.Finished() {
			m.flash = req.taskID + " isn't running"
			return nil
		}
	}
	if m.confirmStop == nil || *m.confirmStop != req {
		m.confirmStop = &req
		m.flash = confirmStopText(sess, req)
		return nil
	}
	m.confirmStop = nil
	m.stopping = &req
	stop := protocol.StopTask{SessionID: sess.ID}
	if req.taskID != "" {
		id := req.taskID
		stop.TaskID = &id
		m.flash = "stopping " + id + "…"
	} else {
		m.flash = "stopping…"
	}
	return m.send.SendCmd(stop)
}

func confirmStopText(sess *state.Session, req stopRequest) string {
	if req.taskID != "" {
		return "press ctrl+q again to stop " + req.taskID
	}
	if n := runningTasks(sess); n > 0 {
		return fmt.Sprintf("press ctrl+q again to stop the orchestrator and %d running task%s", n, plural(n))
	}
	return "press ctrl+q again to stop the orchestrator"
}

func (m *Model) noteStopped(ev protocol.Event) {
	if ev.Type == protocol.SessionEnded && ev.SessionID == m.active && m.flash == endingFlash {
		m.flash = "session ended"
	}
	if m.stopping == nil || ev.SessionID != m.stopping.sessionID {
		return
	}
	sess := m.store.Session(ev.SessionID)
	if sess == nil || !stopFinished(sess, *m.stopping, ev.Type) {
		return
	}
	m.stopping = nil
	if strings.HasPrefix(m.flash, "stopping") {
		m.flash = "stopped"
	}
}

func stopFinished(sess *state.Session, req stopRequest, eventType string) bool {
	if req.taskID != "" {
		task := sess.Tasks[req.taskID]
		return task == nil || task.Finished()
	}
	return runningTasks(sess) == 0 && (eventType == protocol.AwaitingInput || eventType == protocol.SessionEnded)
}
