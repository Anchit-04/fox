package state

import "testing"

func TestTextDeltasBuildALiveReplyThatTheFinishedCallClears(t *testing.T) {
	s := New()
	start(t, s, "s1", "/w")
	feed(t, s, `{"session_id":"s1","seq":0,"type":"text_delta","task_id":null,"text":"Hel"}`)
	feed(t, s, `{"session_id":"s1","seq":0,"type":"text_delta","task_id":null,"text":"lo"}`)
	feed(t, s, `{"session_id":"s1","seq":0,"type":"text_delta","task_id":"t1","text":"working"}`)
	sess := s.Session("s1")
	if sess.Live[""] != "Hello" || sess.Live["t1"] != "working" {
		t.Fatalf("live = %#v", sess.Live)
	}
	feed(t, s, `{"session_id":"s1","seq":2,"type":"model_called","task_id":null,"model_key":"m","duration_ms":1,"input_tokens":1,"output_tokens":1,"cache_read_tokens":0,"cache_write_tokens":0}`)
	if _, ok := sess.Live[""]; ok || sess.Live["t1"] != "working" {
		t.Fatalf("model_called cleared the wrong buffer: %#v", sess.Live)
	}
}

func TestADeltaWithResetStartsTheReplyOver(t *testing.T) {
	s := New()
	start(t, s, "s1", "/w")
	feed(t, s, `{"session_id":"s1","seq":0,"type":"text_delta","task_id":null,"text":"half a rep"}`)
	feed(t, s, `{"session_id":"s1","seq":0,"type":"text_delta","task_id":null,"text":"Fresh","reset":true}`)
	if got := s.Session("s1").Live[""]; got != "Fresh" {
		t.Fatalf("live = %q", got)
	}
}

func TestDeltasDoNotMoveTheSequence(t *testing.T) {
	s := New()
	start(t, s, "s1", "/w")
	feed(t, s, `{"session_id":"s1","seq":5,"type":"agent_turn","task_id":null,"model_key":"m","text":"one"}`)
	feed(t, s, `{"session_id":"s1","seq":0,"type":"text_delta","task_id":null,"text":"x"}`)
	feed(t, s, `{"session_id":"s1","seq":6,"type":"agent_turn","task_id":null,"model_key":"m","text":"two"}`)
	sess := s.Session("s1")
	if last := sess.Entries[len(sess.Entries)-1]; last.Text != "two" {
		t.Fatalf("the next real event was dropped: %#v", last)
	}
	if _, ok := sess.Live[""]; ok {
		t.Fatal("agent_turn didn't clear the live reply")
	}
}
