// Local regression harness. Build against a clean New API checkout.
package main

import (
	"encoding/json"
	"fmt"
	"os"

	"github.com/QuantumNous/new-api/pkg/jsplugin"
	_ "github.com/QuantumNous/new-api/plugins"
)

func main() {
	if len(os.Args) == 3 && os.Args[1] == "routes" {
		r := jsplugin.DefaultRegistry
		const model = "muse-video-2.0"
		show := func(phase string) {
			g := r.Generation()
			b := g.LookupEndpointCandidates("POST", "/v1/videos", model)
			fmt.Printf("%s: %d plugins. POST /v1/videos %s => %d", phase, len(g.Plugins()), model, len(b))
			for _, e := range b {
				fmt.Print(" ", e.Plugin.Meta.Key)
			}
			fmt.Println()
			if (phase == "after" && len(b) != 1) || (phase != "after" && len(b) != 0) {
				panic("unexpected candidate count")
			}
			if v, ok := g.LookupEndpoint("POST", "/v1/videos", "sora-2"); !ok || v.Plugin.Meta.Key != "sora" {
				panic("sora route changed")
			}
			fmt.Println("sora-2 => sora")
			for _, name := range []string{"muse-image-1.0", "muse-image-2.0", model} {
				for _, path := range []string{"/v1/images/generations", "/v1/images/edits", "/v1/videos"} {
					want := phase == "after" && ((name == model && path == "/v1/videos") ||
						(name != model && path != "/v1/videos" && os.Getenv("EXPECT_META_MODE") == "images"))
					found := 0
					for _, e := range g.LookupEndpointCandidates("POST", path, name) {
						if e.Plugin.Meta.Key == "meta-muse-video" {
							found++
						}
					}
					if found > 1 || (found == 1) != want {
						panic("unexpected Meta binding " + path + " " + name)
					}
				}
			}
		}
		for _, proto := range jsplugin.HostProtocols() {
			if proto.Name == "openai_video" {
				for _, op := range proto.Operations {
					fmt.Printf("Host: %s %v %s (model field %q)\n", op.Name, op.Methods, op.Path, op.ModelField)
				}
			}
		}
		show("before")
		src, err := os.ReadFile(os.Args[2])
		if err != nil {
			panic(err)
		}
		plugin, err := r.Register(string(src), jsplugin.Options{})
		if err != nil {
			panic(err)
		}
		if want := os.Getenv("EXPECT_META_MODE"); want != "" {
			checkMode(plugin.Meta, want)
		}
		show("after")
		if e, ok := r.Generation().LookupEndpoint("POST", "/v1/videos", model); !ok || e.Plugin != plugin {
			panic("missing new route")
		}
		if err := r.Unregister(plugin.Meta.Key); err != nil {
			panic(err)
		}
		show("rollback")
		return
	}
	os.Exit(jsplugin.RunCLI(os.Args[1:], os.Stdout, os.Stderr))
}

// Check what the host actually decoded. Invoking convertResponse alone
// doesn't prove that the host registered the seven provider routes.
func checkMode(meta jsplugin.Meta, want string) {
	raw, err := json.Marshal(meta)
	if err != nil {
		panic(err)
	}
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(raw, &fields); err != nil {
		panic(err)
	}
	version := os.Getenv("EXPECT_META_VERSION")
	if version == "" {
		version = "2.3.11"
	}
	expected := []string{"muse-video-2.0"}
	if want == "images" {
		expected = append(expected, "muse-image-2.0", "muse-image-1.0")
		if len(fields["usageProfiles"]) < 3 {
			panic("missing image usage profile")
		}
	}
	if meta.Key != "meta-muse-video" || meta.Version != version || fmt.Sprint(meta.Models) != fmt.Sprint(expected) {
		panic("unexpected task metadata")
	}
	for _, field := range []string{"keyHint", "channelConfig", "relay"} {
		_, found := fields[field]
		if found != (want == "provider") {
			panic("unexpected field presence: " + field)
		}
	}
	if want == "provider" {
		var routes []map[string]any
		if err := json.Unmarshal(fields["relay"], &routes); err != nil || len(routes) != 7 {
			panic("unexpected provider routes")
		}
	} else if want != "video" && want != "images" {
		panic("unknown manifest mode")
	}
	fmt.Println("Verified manifest:", want)
}
