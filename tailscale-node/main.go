// RoomCam's application-scoped Tailscale endpoint. The parent owns the UI,
// TLS listener and lifetime. Only RoomCam TCP 2220 is served on the tailnet.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"os"
	"regexp"
	"strconv"
	"strings"
	"time"

	"tailscale.com/tsnet"
)

var login = regexp.MustCompile(`^https://login\.tailscale\.com/a/([A-Za-z0-9_-]{6,128})$`)

type event struct {
	State string
	Code  string `json:",omitempty"`
	Name  string `json:",omitempty"`
	IP    string `json:",omitempty"`
}

// Leave the authenticated RoomCam TLS stream intact end to end.
func servePeer(peer net.Conn, address string) {
	defer peer.Close()
	host, err := net.DialTimeout("tcp4", address, 3*time.Second)
	if err != nil {
		return
	}
	defer host.Close()
	go func() {
		io.Copy(host, peer)
		host.Close()
	}()
	io.Copy(peer, host)
}

func run(ctx context.Context, dir, name string, port int, out *json.Encoder) error {
	if port < 1024 || port > 65535 || !regexp.MustCompile(`^roomcam-[a-z0-9-]{1,45}$`).MatchString(name) {
		return errors.New("invalid local endpoint")
	}
	// The host must never automatically enroll using inherited automation keys.
	for _, v := range os.Environ() {
		key, _, _ := strings.Cut(v, "=")
		upper := strings.ToUpper(key)
		if strings.HasPrefix(upper, "TS_") || strings.HasPrefix(upper, "TSNET_") {
			os.Unsetenv(key)
		}
	}
	node := &tsnet.Server{Dir: dir, Hostname: name, UserLogf: func(string, ...any) {}}
	defer node.Close()
	client, err := node.LocalClient()
	if err != nil {
		return err
	}
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	var listener net.Listener
	var previous event
	stopped := make(chan error, 1)
	for {
		select {
		case <-ctx.Done():
			return nil
		case err := <-stopped:
			return err
		case <-ticker.C:
		}
		status, err := client.StatusWithoutPeers(ctx)
		if err != nil {
			return err
		}
		update := event{State: status.BackendState}
		switch status.BackendState {
		case "NeedsLogin":
			if status.AuthURL != "" {
				parts := login.FindStringSubmatch(status.AuthURL)
				if len(parts) != 2 {
					return errors.New("unsupported sign-in link")
				}
				update.Code = parts[1]
			}
		case "Running":
			for _, ip := range status.TailscaleIPs {
				if ip.Is4() {
					update.IP = ip.String()
					break
				}
			}
			if update.IP == "" {
				return errors.New("IPv4 is required")
			}
			update.Name = name
			if status.Self != nil && status.Self.DNSName != "" {
				update.Name = strings.TrimSuffix(status.Self.DNSName, ".")
			}
			if listener == nil {
				listener, err = node.Listen("tcp4", ":2220")
				if err != nil {
					return err
				}
				defer listener.Close()
				go func(l net.Listener) {
					for {
						peer, err := l.Accept()
						if err != nil {
							stopped <- err
							return
						}
						go servePeer(peer, net.JoinHostPort("127.0.0.1", strconv.Itoa(port)))
					}
				}(listener)
			}
		}
		if update != previous {
			if err := out.Encode(update); err != nil {
				return err
			}
			previous = update
		}
	}
}

func main() {
	if len(os.Args) != 4 {
		os.Exit(2)
	}
	port, err := strconv.Atoi(os.Args[3])
	if err != nil {
		os.Exit(2)
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	// Losing the host process or pressing Stop closes the parent pipe.
	go func() { io.Copy(io.Discard, os.Stdin); cancel() }()
	if err := run(ctx, os.Args[1], os.Args[2], port, json.NewEncoder(os.Stdout)); err != nil && ctx.Err() == nil {
		os.Exit(1)
	}
}
