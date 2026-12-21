// SPDX-License-Identifier: MIT
package main

import (
	"strings"
	"testing"
)

func TestRegistrationGuards(t *testing.T) {
	c := boundChannel{Status: 1, Models: model}
	if incompatible(c, "provider", "video") != "" {
		t.Fatal("pure video should remain available")
	}
	for _, field := range []string{"muse-spark-1.3", "muse-image-1.0", "muse-image-2.0", "sam-3.1"} {
		c.Models = model + "," + field
		if incompatible(c, "provider", "images") == "" || incompatible(c, "provider", "video") == "" {
			t.Fatal(field)
		}
		if incompatible(c, "provider", "provider") != "" {
			t.Fatal("same mode")
		}
	}
	c.Models = model
	c.Test = "muse-catalog-check"
	if !strings.Contains(incompatible(c, "provider", "video"), "目录") {
		t.Fatal("catalog check lost")
	}
	c.Status = 2
	if incompatible(c, "provider", "video") != "" {
		t.Fatal("disabled legacy channel")
	}
	p := pluginStatus{}
	p.Meta.Key = pluginKey
	p.Meta.Version = pluginRelease
	src := modeLiteral("auto") + "\n//unexpected source"
	p.Hash = modeHash(src)
	if _, _, err := modeSource(src, p, "images"); err == nil {
		t.Fatal("accepted non-release source")
	}
}
