package stl

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"github.com/gotd/td/telegram"
	"github.com/gotd/td/telegram/downloader"
	"github.com/gotd/td/telegram/peers"
	"github.com/gotd/td/tg"
	"github.com/iyear/tdl/core/storage"
	"github.com/iyear/tdl/core/tmedia"
	"github.com/iyear/tdl/core/util/tutil"
	"io"
	"os"
	"path/filepath"
	"strings"
)

func verifyPreview(m *tg.Message, chat int64, topic, id int, mediaID int64) (*tmedia.Media, error) {
	peer, ok := m.PeerID.(*tg.PeerChannel)
	if !ok || chat <= 0 || topic <= 0 || id <= 0 || mediaID == 0 || peer.ChannelID != chat || m.ID != id {
		return nil, fmt.Errorf("preview outside approved source")
	}
	if m.ID != topic {
		reply, ok := m.ReplyTo.(*tg.MessageReplyHeader)
		if !ok || !reply.ForumTopic {
			return nil, fmt.Errorf("preview is not a forum reply")
		}
		parent := reply.ReplyToTopID
		if parent == 0 {
			parent = reply.ReplyToMsgID
		}
		if parent != topic {
			return nil, fmt.Errorf("preview outside selected creator topic")
		}
	}
	switch media := m.Media.(type) {
	case *tg.MessageMediaPhoto:
		photo, ok := media.Photo.(*tg.Photo)
		if !ok || photo.ID != mediaID || len(photo.Sizes) == 0 {
			return nil, fmt.Errorf("preview photo changed")
		}
	case *tg.MessageMediaDocument:
		doc, ok := media.Document.(*tg.Document)
		if !ok || doc.ID != mediaID {
			return nil, fmt.Errorf("preview document changed")
		}
		name := strings.ToLower(tmedia.GetDocumentName(doc))
		ext := filepath.Ext(name)
		image := ext == ".jpg" || ext == ".jpeg" || ext == ".png" || ext == ".webp"
		renders := ext == ".zip" && (strings.Contains(name, "render") || strings.Contains(name, "preview") || strings.Contains(name, "image") || strings.Contains(name, "picture"))
		if !image && !renders {
			return nil, fmt.Errorf("only preview images and render ZIPs are allowed")
		}
	default:
		return nil, fmt.Errorf("message has no supported preview")
	}
	file, ok := tmedia.GetMedia(m)
	if !ok || file.Size <= 0 || file.Size > 32*1024*1024 || file.DC <= 0 {
		return nil, fmt.Errorf("preview exceeds size limit or has invalid metadata")
	}
	return file, nil
}

type boundedPreviewWriter struct {
	out       io.Writer
	remaining int64
}

func (w *boundedPreviewWriter) Write(p []byte) (int, error) {
	if int64(len(p)) > w.remaining {
		return 0, fmt.Errorf("preview exceeded expected size")
	}
	n, e := w.out.Write(p)
	w.remaining -= int64(n)
	return n, e
}

func previewAPI(home, target int, primary *tg.Client, connect func() (telegram.CloseInvoker, error)) (*tg.Client, func(), error) {
	if home == target {
		return primary, func() {}, nil
	}
	pool, err := connect()
	if err != nil {
		return nil, nil, err
	}
	return tg.NewClient(pool), func() { _ = pool.Close() }, nil
}

func DownloadPreview(ctx context.Context, c *telegram.Client, kv storage.Storage, source Source, topic, id int, mediaID int64, output, receipt string) error {
	if output == "" || receipt == "" {
		return fmt.Errorf("missing preview output")
	}
	manager := peers.Options{Storage: storage.NewPeers(kv)}.Build(c.API())
	peer, err := tutil.GetInputPeer(ctx, manager, fmt.Sprint(source.ChatID))
	if err != nil {
		return err
	}
	msg, err := tutil.GetSingleMessage(ctx, c.API(), peer.InputPeer(), id)
	if err != nil {
		return err
	}
	media, err := verifyPreview(msg, source.ChatID, topic, id, mediaID)
	if err != nil {
		return err
	}
	api, closePool, err := previewAPI(c.Config().ThisDC, media.DC, c.API(), func() (telegram.CloseInvoker, error) { return c.DC(ctx, media.DC, 1) })
	if err != nil {
		return err
	}
	defer closePool()
	f, err := os.OpenFile(output, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	complete := false
	defer func() {
		f.Close()
		if !complete {
			os.Remove(output)
		}
	}()
	hash := sha256.New()
	writer := &boundedPreviewWriter{out: io.MultiWriter(f, hash), remaining: media.Size}
	_, err = downloader.NewDownloader().Download(api, media.InputFileLoc).Stream(ctx, writer)
	if err != nil {
		return err
	}
	if writer.remaining != 0 {
		return fmt.Errorf("preview size mismatch")
	}
	if err = f.Sync(); err != nil {
		return err
	}
	if err = f.Close(); err != nil {
		return err
	}
	if err = WriteJSON(receipt, map[string]any{"message_id": id, "media_id": mediaID, "size": media.Size, "filename": media.Name, "sha256": hex.EncodeToString(hash.Sum(nil))}); err != nil {
		return err
	}
	complete = true
	return nil
}
