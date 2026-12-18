// Local regression harness. Build from an external New API rc.53 checkout.
package main

import (
	"fmt"
	"github.com/QuantumNous/new-api/pkg/jsplugin"
	_ "github.com/QuantumNous/new-api/plugins"
	"os"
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
