package stl

import (
	"bytes"
	"errors"
	"github.com/gotd/td/telegram"
	"github.com/gotd/td/tg"
	"testing"
)

func TestPreviewHomeDCDoesNotExportAuthorization(t *testing.T) {
	primary := &tg.Client{}
	calls := 0
	failure := errors.New("connection failed")
	connect := func() (telegram.CloseInvoker, error) { calls++; return nil, failure }
	api, closePool, err := previewAPI(2, 2, primary, connect)
	if err != nil || api != primary || calls != 0 {
		t.Fatal("home DC must reuse primary without exporting auth")
	}
	closePool()
	_, _, err = previewAPI(2, 4, primary, connect)
	if calls != 1 || !errors.Is(err, failure) {
		t.Fatal("other DC must use the dedicated connection")
	}
}

func TestPreviewScopeAndLimits(t *testing.T) {
	photo := &tg.Photo{ID: 7, DCID: 2, Sizes: []tg.PhotoSizeClass{&tg.PhotoSize{Type: "x", W: 100, H: 100, Size: 100}}}
	m := &tg.Message{ID: 201, PeerID: &tg.PeerChannel{ChannelID: 123}, ReplyTo: &tg.MessageReplyHeader{ForumTopic: true, ReplyToTopID: 200}, Media: &tg.MessageMediaPhoto{Photo: photo}}
	m.SetMedia(m.Media)
	if _, err := verifyPreview(m, 123, 200, 201, 7); err != nil {
		t.Fatal(err)
	}
	for _, request := range [][4]int64{{999, 200, 201, 7}, {123, 999, 201, 7}, {123, 200, 202, 7}, {123, 200, 201, 8}} {
		if _, err := verifyPreview(m, request[0], int(request[1]), int(request[2]), request[3]); err == nil {
			t.Fatal("wrong scope or identity accepted")
		}
	}
	photo.Sizes = []tg.PhotoSizeClass{&tg.PhotoSize{Type: "x", Size: 33 * 1024 * 1024}}
	if _, err := verifyPreview(m, 123, 200, 201, 7); err == nil {
		t.Fatal("oversized photo accepted")
	}
	document := &tg.Document{ID: 7, DCID: 2, Size: 100, Attributes: []tg.DocumentAttributeClass{&tg.DocumentAttributeFilename{FileName: "Models.zip"}}}
	m.Media = &tg.MessageMediaDocument{Document: document}
	if _, err := verifyPreview(m, 123, 200, 201, 7); err == nil {
		t.Fatal("model archive accepted as preview")
	}
	document.Attributes = []tg.DocumentAttributeClass{&tg.DocumentAttributeFilename{FileName: "Release renders.zip"}}
	if _, err := verifyPreview(m, 123, 200, 201, 7); err != nil {
		t.Fatal(err)
	}
	var output bytes.Buffer
	writer := &boundedPreviewWriter{out: &output, remaining: 2}
	if _, err := writer.Write([]byte("123")); err == nil || output.Len() != 0 {
		t.Fatal("download limit ignored")
	}
}
