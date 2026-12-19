// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"strconv"

	"time"

	_ "modernc.org/sqlite"
)

// This schema belongs only to this gateway. Zero is an unproven creator,
// never a wildcard. Never infer a token ID from a name, IP or file reader.
const schema = `
CREATE TABLE policies(user_id INTEGER PRIMARY KEY CHECK(user_id>0),mode TEXT NOT NULL CHECK(mode IN ('account','token')));
CREATE TABLE audit(seq INTEGER PRIMARY KEY,at INTEGER NOT NULL,actor INTEGER NOT NULL,user_id INTEGER NOT NULL,old_mode TEXT NOT NULL,new_mode TEXT NOT NULL);
CREATE TABLE files (
 seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT UNIQUE NOT NULL,owner_id INTEGER NOT NULL CHECK(owner_id>0),
 token_id INTEGER NOT NULL CHECK(token_id>=0), filename TEXT NOT NULL,mime TEXT NOT NULL,
 created_at INTEGER NOT NULL,expires_at INTEGER,content BLOB NOT NULL,bytes INTEGER GENERATED ALWAYS AS (length(content)) STORED);
CREATE INDEX files_owner_seq ON files(owner_id,seq);
CREATE INDEX files_expiry ON files(expires_at) WHERE expires_at IS NOT NULL;
CREATE TABLE members (project TEXT NOT NULL,user_id INTEGER NOT NULL CHECK(user_id>0),can_reuse INTEGER NOT NULL,PRIMARY KEY(project,user_id));
CREATE TABLE shares (project TEXT NOT NULL,owner_id INTEGER NOT NULL,resource TEXT NOT NULL,PRIMARY KEY(project,resource),
 FOREIGN KEY(project,owner_id) REFERENCES members(project,user_id) ON DELETE CASCADE);
CREATE TABLE video(
 seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT NOT NULL UNIQUE,owner_id INTEGER NOT NULL CHECK(owner_id>0),
 token_id INTEGER NOT NULL CHECK(token_id>=0),created_at INTEGER NOT NULL,status TEXT NOT NULL,channel_id INTEGER NOT NULL DEFAULT 0,
 kind TEXT NOT NULL DEFAULT 'video' CHECK(kind IN ('video','file')));
CREATE INDEX videos_owner_seq ON video(owner_id,seq);
CREATE TABLE sites(channel_id INTEGER PRIMARY KEY,main TEXT NOT NULL,compat TEXT NOT NULL);
CREATE TABLE imports(name TEXT PRIMARY KEY,at INTEGER NOT NULL);
PRAGMA user_version=1;
`

func openDB(path string, init bool) (*sql.DB, error) {
	if !filepath.IsAbs(path) {
		return nil, errors.New("absolute SQLite path required")
	}
	if init {
		f, e := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
		if e != nil {
			return nil, errors.New("cannot create new SQLite file, existing files are never replaced")
		}
		if e = f.Close(); e != nil {
			return nil, e
		}
	}
	u := url.URL{Scheme: "file", Path: path, RawQuery: "mode=rw&_pragma=busy_timeout(5000)&_pragma=foreign_keys(1)&_pragma=journal_mode(WAL)&_pragma=synchronous(FULL)&_pragma=temp_store(MEMORY)&_txlock=immediate"}
	db, e := sql.Open("sqlite", u.String())
	if e != nil {
		return nil, e
	}
	db.SetMaxOpenConns(1)
	if init {
		tx, err := db.Begin()
		if err == nil {
			if _, err = tx.Exec(schema); err == nil {
				err = tx.Commit()
			} else {
				_ = tx.Rollback()
			}
		}
		if err != nil {
			db.Close()
			return nil, err
		}
	}
	var v int
	if db.QueryRow("pragma user_version").Scan(&v) != nil || v != 1 {
		db.Close()
		return nil, errors.New("expected initialized Meta Resources v1 database")
	}
	return db, nil
}

func mode(ctx context.Context, db interface {
	QueryRowContext(context.Context, string, ...any) *sql.Row
}, uid int64) (string, error) {
	var m string
	e := db.QueryRowContext(ctx, "SELECT coalesce((select mode from policies where user_id=?),'account')", uid).Scan(&m)
	if m != "account" && m != "token" {
		return "", errors.New("invalid policy")
	}
	return m, e
}
func setMode(ctx context.Context, db *sql.DB, actor, uid int64, m string) error {
	if uid < 1 || actor < 0 || (m != "account" && m != "token") {
		return errors.New("invalid policy")
	}
	tx, e := db.BeginTx(ctx, nil)
	if e != nil {
		return e
	}
	defer tx.Rollback()
	old, e := mode(ctx, tx, uid)
	if e != nil {
		return e
	}
	if old == m {
		return nil
	}
	if _, e = tx.ExecContext(ctx, "insert into policies values(?,?) on conflict(user_id) do update set mode=excluded.mode", uid, m); e != nil {
		return e
	}
	if _, e = tx.ExecContext(ctx, "insert into audit(at,actor,user_id,old_mode,new_mode) values(?,?,?,?,?)", time.Now().Unix(), actor, uid, old, m); e != nil {
		return e
	}
	return tx.Commit()
}

// Shared project listings never override either party's token isolation.
// The same predicate protects pagination cursors, content and reference expansion.
const owned = `f.owner_id=?1 AND (f.token_id=?3 OR NOT EXISTS(SELECT 1 FROM policies WHERE user_id=?1 AND mode='token'))`
const visible = `((?2='' AND ` + owned + `) OR (?2<>'' AND NOT EXISTS(SELECT 1 FROM policies WHERE user_id IN (?1,f.owner_id) AND mode='token')
 AND EXISTS(SELECT 1 FROM shares s JOIN members m ON m.project=s.project
 WHERE s.project=?2 AND s.resource=f.id AND s.owner_id=f.owner_id AND m.user_id=?1)))`

func (a *app) domains(ctx context.Context, id string) (string, string) {
	var p, q string
	// Before a channel has been reconciled, only use a pair common to all
	// configured Meta channels. Otherwise leave the original relative link.
	e := a.db.QueryRowContext(ctx, `select main,compat from sites
 where channel_id=(select channel_id from video where id=?1)
 or ((select channel_id from video where id=?1)=0 and
 (select count(*) from (select distinct main,compat from sites))=1) limit 1`, id).Scan(&p, &q)
	if e != nil {
		return "", ""
	}
	return p, q
}

func operator(db *sql.DB, args []string) error {
	usage := errors.New("policy USER_ID [account|token] | member PROJECT USER_ID read|reuse|remove | share PROJECT USER_ID RESOURCE add|remove")
	if len(args) < 2 {
		return usage
	}
	idx := 1
	if args[0] != "policy" {
		idx = 2
	}
	if len(args) <= idx {
		return usage
	}
	uid, e := strconv.ParseInt(args[idx], 10, 64)
	if e != nil || uid < 1 {
		return usage
	}
	ctx := context.Background()
	if args[0] == "policy" {
		if len(args) > 3 {
			return usage
		}
		if len(args) == 3 {
			if e = setMode(ctx, db, 0, uid, args[2]); e != nil {
				return e
			}
		}
		m, e := mode(ctx, db, uid)
		if e == nil {
			fmt.Println(uid, m)
		}
		return e
	}
	p := args[1]
	if !projectID.MatchString(p) {
		return usage
	}
	switch {
	case args[0] == "member" && len(args) == 4:
		switch args[3] {
		case "remove":
			_, e = db.Exec("delete from members where project=? and user_id=?", p, uid)
		case "read", "reuse":
			_, e = db.Exec("insert into members values(?,?,?) on conflict(project,user_id) do update set can_reuse=excluded.can_reuse", p, uid, args[3] == "reuse")
		default:
			return usage
		}
	case args[0] == "share" && len(args) == 5:
		id := args[3]
		if !(taskID.MatchString(id) || fileID.MatchString(id)) {
			return usage
		}
		switch args[4] {
		case "remove":
			_, e = db.Exec("delete from shares where project=? and owner_id=? and resource=?", p, uid, id)
		case "add":
			var n int
			e = db.QueryRow("select count(*) from (select owner_id,id from files union all select owner_id,id from video where kind='video') where owner_id=? and id=?", uid, id).Scan(&n)
			if e != nil || n != 1 {
				return errors.New("resource owner mismatch")
			}
			_, e = db.Exec("insert into shares values(?,?,?) on conflict do nothing", p, uid, id)
		default:
			return usage
		}
	default:
		return usage
	}
	return e
}
