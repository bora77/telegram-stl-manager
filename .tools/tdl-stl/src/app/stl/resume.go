package stl

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"time"
)

type resumeIdentity struct {
	Chat     int64  `json:"chat"`
	Topic    int    `json:"topic"`
	Message  int    `json:"message"`
	Document int64  `json:"document"`
	Size     int64  `json:"size"`
	Filename string `json:"filename"`
}

type savedChunk struct {
	Size   int    `json:"size"`
	SHA256 string `json:"sha256"`
}

type resumeRecord struct {
	Version  int                  `json:"version"`
	Identity resumeIdentity       `json:"identity"`
	Chunks   map[int64]savedChunk `json:"chunks"`
}

type resumeCheckpoint struct {
	path    string
	record  resumeRecord
	unsaved int64
	last    time.Time
}

func chunkIdentity(o Options) resumeIdentity {
	return resumeIdentity{o.ChatID, o.Topic, o.Message, o.DocumentID, o.Size, o.Filename}
}

func openResume(ctx context.Context, file *os.File, o Options, e *Events) (*countWriter, error) {
	w := &countWriter{file: file, total: o.Size, events: e, chunks: map[int64]int{}}
	path := o.Output + ".resume.json"
	cp := &resumeCheckpoint{path: path, record: resumeRecord{Version: 1, Identity: chunkIdentity(o), Chunks: map[int64]savedChunk{}}, last: time.Now()}
	if info, err := os.Lstat(path); err == nil && (!info.Mode().IsRegular() || info.Size() > 16*1024*1024) {
		return nil, errors.New("invalid transfer checkpoint")
	}
	data, err := os.ReadFile(path)
	if err != nil && !os.IsNotExist(err) {
		return nil, err
	}
	var saved resumeRecord
	if len(data) > 16*1024*1024 {
		return nil, errors.New("transfer checkpoint too large")
	}
	if len(data) > 0 {
		if json.Unmarshal(data, &saved) != nil || saved.Version != 1 || saved.Identity != cp.record.Identity {
			return nil, errors.New("transfer checkpoint does not match this attachment; use Restart unfinished")
		}
	}
	if e != nil {
		if err = e.Emit("resume_check", nil); err != nil {
			return nil, err
		}
	}
	buffer := make([]byte, partSize)
	for offset, chunk := range saved.Chunks {
		if err = ctx.Err(); err != nil {
			return nil, err
		}
		if offset < 0 || offset >= o.Size || offset%partSize != 0 || chunk.Size != int(min(int64(partSize), o.Size-offset)) {
			continue
		}
		n, readErr := file.ReadAt(buffer[:chunk.Size], offset)
		if readErr != nil || n != chunk.Size {
			continue
		}
		hash := sha256.Sum256(buffer[:n])
		if hex.EncodeToString(hash[:]) != chunk.SHA256 {
			continue
		}
		w.chunks[offset] = n
		w.done += int64(n)
		cp.record.Chunks[offset] = chunk
	}
	info, err := file.Stat()
	if err != nil {
		return nil, err
	}
	if info.Size() > o.Size {
		return nil, errors.New("partial transfer exceeds expected attachment size")
	}
	if w.done == 0 && info.Size() > 0 {
		if e != nil {
			if err = e.Emit("resume_unavailable", map[string]any{"reason": "No checksum-verified chunks are available; restarting this incomplete file."}); err != nil {
				return nil, err
			}
		}
		if err = file.Truncate(0); err != nil {
			return nil, err
		}
	}
	w.checkpoint = cp
	if err = w.flushCheckpoint(); err != nil {
		return nil, err
	}
	return w, nil
}

func (w *countWriter) flushCheckpoint() error {
	if w.checkpoint == nil {
		return nil
	}
	if err := w.file.Sync(); err != nil {
		return fmt.Errorf("sync partial download: %w", err)
	}
	if err := WriteJSON(w.checkpoint.path, w.checkpoint.record); err != nil {
		return fmt.Errorf("save download checkpoint: %w", err)
	}
	w.checkpoint.unsaved = 0
	w.checkpoint.last = time.Now()
	return nil
}

func (w *countWriter) recordChunk(offset int64, data []byte) error {
	if w.checkpoint == nil {
		return nil
	}
	hash := sha256.Sum256(data)
	w.checkpoint.record.Chunks[offset] = savedChunk{len(data), hex.EncodeToString(hash[:])}
	w.checkpoint.unsaved += int64(len(data))
	if w.checkpoint.unsaved >= 16*1024*1024 || time.Since(w.checkpoint.last) >= 3*time.Second {
		return w.flushCheckpoint()
	}
	return nil
}

func openPartial(path string) (*os.File, error) {
	if info, err := os.Lstat(path); err == nil && !info.Mode().IsRegular() {
		return nil, errors.New("invalid partial download file")
	}
	f, err := os.OpenFile(path, os.O_CREATE|os.O_RDWR, 0600)
	if err != nil {
		return nil, err
	}
	info, err := f.Stat()
	current, statErr := os.Lstat(path)
	if err != nil || statErr != nil || !info.Mode().IsRegular() || !os.SameFile(info, current) {
		f.Close()
		return nil, errors.New("partial download changed during opening")
	}
	return f, nil
}
