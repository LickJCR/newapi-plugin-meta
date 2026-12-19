// SPDX-License-Identifier: MIT
package main

import (
	"bufio"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"time"
)

// A manifest and an end record make truncated pipes a rollback, never a
// successful partial migration. Read one base64-encoded file at a time.
type legacyRow struct {
	Kind, Project, ID, Name, Mime, SHA256 string
	Owner, Seq, Created, Bytes            int64
	Expires                               *int64
	Content                               []byte
	Reuse                                 bool
	Files, Members, Shares                int64
}

func importLegacy(db *sql.DB, r io.Reader) error {
	tx, e := db.Begin()
	if e != nil {
		return e
	}
	defer tx.Rollback()
	var n int
	if tx.QueryRow("select (select count(*) from files)+(select count(*) from members)+(select count(*) from shares)+(select count(*) from imports where name='legacy')").Scan(&n) != nil || n != 0 {
		return errors.New("legacy import requires an empty file and project store")
	}
	scanner := bufio.NewScanner(r)
	scanner.Buffer(make([]byte, 64<<10), 72<<20)
	var files, size, members, shares, last int64
	var header legacyRow
	done := false
	line := 0
	for scanner.Scan() {
		line++
		var row legacyRow
		if done || json.Unmarshal(scanner.Bytes(), &row) != nil || line == 1 && row.Kind != "meta-resources-2.2" {
			return fmt.Errorf("invalid export record %d", line)
		}
		switch row.Kind {
		case "meta-resources-2.2":
			if line != 1 {
				return errors.New("repeated header")
			}
			header = row
		case "file":
			if row.Owner <= 0 || row.Seq <= last || !fileID.MatchString(row.ID) || row.Name == "" || row.Mime == "" || row.Bytes != int64(len(row.Content)) || row.Bytes <= 0 || fmt.Sprintf("%x", sha256.Sum256(row.Content)) != row.SHA256 {
				return fmt.Errorf("invalid file or checksum at record %d", line)
			}
			_, e = tx.Exec("insert into files(seq,id,owner_id,token_id,filename,mime,created_at,expires_at,content) values(?,?,?,0,?,?,?,?,?)", row.Seq, row.ID, row.Owner, row.Name, row.Mime, row.Created, row.Expires, row.Content)
			last = row.Seq
			files++
			size += row.Bytes
		case "member":
			if !projectID.MatchString(row.Project) || row.Owner <= 0 {
				return errors.New("invalid member")
			}
			_, e = tx.Exec("insert into members values(?,?,?)", row.Project, row.Owner, row.Reuse)
			members++
		case "share":
			if !projectID.MatchString(row.Project) || row.Owner <= 0 || row.ID == "" {
				return errors.New("invalid share")
			}
			_, e = tx.Exec("insert into shares values(?,?,?)", row.Project, row.Owner, row.ID)
			shares++
		case "end":
			done = true
		default:
			return errors.New("unknown export record")
		}
		if e != nil {
			return fmt.Errorf("export record %d failed, no changes", line)
		}
	}
	if scanner.Err() != nil || !done || files != header.Files || members != header.Members || shares != header.Shares || size != header.Bytes {
		return errors.New("incomplete export or manifest mismatch")
	}
	if _, e = tx.Exec("insert into imports values('legacy',?)", time.Now().Unix()); e != nil {
		return e
	}
	if e = tx.Commit(); e != nil {
		return e
	}
	return totals(db)
}
