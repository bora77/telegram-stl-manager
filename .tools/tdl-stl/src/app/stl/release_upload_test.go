package stl

import (
	"encoding/json"
	"github.com/gotd/td/tg"
	"os"
	"path/filepath"
	"testing"
)

func TestReleaseReceiptUsesSentMessageID(t *testing.T) {
	path := filepath.Join(t.TempDir(), "progress.json")
	updates := &tg.Updates{Updates: []tg.UpdateClass{&tg.UpdateNewMessage{Message: &tg.Message{ID: 42}}}}
	if err := writeReleaseReceipt(path, updates, 750); err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var receipt map[string]int64
	if err := json.Unmarshal(data, &receipt); err != nil {
		t.Fatal(err)
	}
	if receipt["sent_message_id"] != 42 || receipt["uploaded"] != 750 {
		t.Fatalf("bad receipt: %v", receipt)
	}
	for _, updates := range []tg.UpdatesClass{&tg.Updates{}, &tg.Updates{Updates: []tg.UpdateClass{&tg.UpdateNewMessage{Message: &tg.Message{ID: 0}}}}} {
		if err := writeReleaseReceipt(path, updates, 750); err == nil {
			t.Fatal("invalid receipt accepted")
		}
	}
}
