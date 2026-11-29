package stl

import (
	"bytes"
	"context"
	"github.com/gotd/td/telegram/downloader"
	"github.com/gotd/td/tg"
	"github.com/iyear/tdl/core/tmedia"
	"os"
	"path/filepath"
	"sync"
	"testing"
)

func TestPersistentResumeVerifiesChunksAndFetchesOnlyGaps(t *testing.T) {
	for _, damage := range []bool{false, true} {
		t.Run(map[bool]string{false: "gap", true: "corrupt"}[damage], func(t *testing.T) {
			o, e, _, _ := speedFixture(t)
			o.Output = filepath.Join(t.TempDir(), "payload")
			o.Size = 3*partSize + 17
			o.Server = "manual"
			f, err := openPartial(o.Output)
			if err != nil {
				t.Fatal(err)
			}
			w, err := openResume(context.Background(), f, o, e)
			if err != nil {
				t.Fatal(err)
			}
			for _, offset := range []int64{0, 2 * partSize, 3 * partSize} {
				n := int(min(int64(partSize), o.Size-offset))
				if _, err = w.WriteAt(bytes.Repeat([]byte{byte(offset / partSize)}, n), offset); err != nil {
					t.Fatal(err)
				}
			}
			if err = w.flushCheckpoint(); err != nil {
				t.Fatal(err)
			}
			f.Close()
			f, err = openPartial(o.Output)
			if err != nil {
				t.Fatal(err)
			}
			defer f.Close()
			if damage {
				if _, err = f.WriteAt([]byte{99}, 2*partSize); err != nil {
					t.Fatal(err)
				}
			}
			requested := map[int64]int{}
			var mu sync.Mutex
			hooks := transferHooks{connect: func(context.Context, string) (downloader.Client, func(), error) {
				return functionClient{get: func(ctx context.Context, r *tg.UploadGetFileRequest) (tg.UploadFileClass, error) {
					mu.Lock()
					requested[r.Offset]++
					mu.Unlock()
					return strictFileClient{size: o.Size}.UploadGetFile(ctx, r)
				}}, func() {}, nil
			}, monitor: func(Options, string) *speedMonitor { return nil }}
			err = transferWithSwitches(context.Background(), &tmedia.Media{Size: o.Size}, o, e, f, "manual", hooks)
			if err != nil {
				t.Fatal(err)
			}
			if requested[0] != 0 || requested[3*partSize] != 0 || requested[partSize] != 1 || (requested[2*partSize] == 1) != damage {
				t.Fatal(requested)
			}
			data, err := os.ReadFile(o.Output)
			if err != nil {
				t.Fatal(err)
			}
			if int64(len(data)) != o.Size {
				t.Fatal("wrong size")
			}
			for i, value := range data {
				if value != byte(i/partSize) {
					t.Fatalf("bad byte at %d", i)
				}
			}
			events := readTestEvents(t, e)
			resumed := false
			for _, event := range events {
				if event["event"] == "download_resumed" {
					resumed = true
				}
			}
			if !resumed {
				t.Fatal("missing resumed event")
			}
		})
	}
}

func TestResumeRejectsChangedIdentityAndLegacySparseFile(t *testing.T) {
	o, e, _, _ := speedFixture(t)
	o.Output = filepath.Join(t.TempDir(), "payload")
	o.Size = 3 * partSize
	f, err := openPartial(o.Output)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	if _, err = f.WriteAt([]byte{1}, o.Size-1); err != nil {
		t.Fatal(err)
	}
	w, err := openResume(context.Background(), f, o, e)
	if err != nil {
		t.Fatal(err)
	}
	if w.done != 0 || len(w.chunks) != 0 {
		t.Fatal("trusted a legacy sparse file")
	}
	o.DocumentID++
	if _, err = openResume(context.Background(), f, o, e); err == nil {
		t.Fatal("accepted changed document")
	}
}
