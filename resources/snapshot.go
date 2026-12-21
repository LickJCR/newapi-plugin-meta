// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"database/sql"
	"errors"
	"io"
	"net/url"
	"os"
	"path/filepath"
	"time"

	"modernc.org/sqlite"
)

// Keep the reader in the same mount and locking domain as the serving process.
// No HTTP endpoint, no binding key in the stream and no writes to the live DB.
func onlineSnapshot(ctx context.Context, path, scratch string, dst io.Writer) error {
	work, err := os.MkdirTemp(scratch, "work-backup-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(work)
	copyPath := filepath.Join(work, "snapshot.db")
	if err = copyPages(ctx, path, copyPath); err != nil {
		return err
	}
	f, err := os.Open(copyPath)
	if err != nil {
		return err
	}
	defer f.Close()
	_, err = io.Copy(dst, f)
	return err
}

func copyPages(ctx context.Context, path, copyPath string) error {
	src := url.URL{Scheme: "file", Path: path, RawQuery: "mode=ro&_pragma=busy_timeout(2000)&_pragma=trusted_schema(0)"}
	db, err := sql.Open("sqlite", src.String())
	if err != nil {
		return err
	}
	defer db.Close()
	conn, err := db.Conn(ctx)
	if err != nil {
		return err
	}
	defer conn.Close()
	// Pin a read transaction so concurrent WAL commits cannot restart the copy.
	if _, err = conn.ExecContext(ctx, "BEGIN"); err != nil {
		return err
	}
	defer conn.ExecContext(context.Background(), "ROLLBACK")
	var v int
	if err = conn.QueryRowContext(ctx, "PRAGMA user_version").Scan(&v); err != nil {
		return err
	}
	if v != 1 {
		return errors.New("unsupported snapshot schema")
	}
	return conn.Raw(func(driver any) (result error) {
		source, ok := driver.(interface {
			NewBackup(string) (*sqlite.Backup, error)
		})
		if !ok {
			return errors.New("SQLite backup unavailable")
		}
		target := url.URL{Scheme: "file", Path: copyPath, RawQuery: "mode=rwc"}
		b, err := source.NewBackup(target.String())
		if err != nil {
			return err
		}
		defer func() { result = errors.Join(result, b.Finish()) }()
		for {
			if err := ctx.Err(); err != nil {
				return err
			}
			more, err := b.Step(256)
			if err != nil {
				var failure *sqlite.Error
				if !errors.As(err, &failure) || (failure.Code()&255 != 5 && failure.Code()&255 != 6) {
					return err
				}
				select {
				case <-ctx.Done():
					return ctx.Err()
				case <-time.After(50 * time.Millisecond):
				}
				continue
			}
			if !more {
				return nil
			}
		}
	})
}
