// A thin client with the UI bundle and the CAD viewer.
package main

import (
	"embed"
	"flag"
	"fmt"
	"io/fs"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"time"
)

//go:embed dist
var bundle embed.FS

func openWindow(address string) error {
	if runtime.GOOS == "linux" {
		return exec.Command("xdg-open", address).Start()
	}
	for _, key := range []string{"ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"} {
		if root := os.Getenv(key); root != "" {
			edge := filepath.Join(root, "Microsoft", "Edge", "Application", "msedge.exe")
			if _, err := os.Stat(edge); err == nil {
				return exec.Command(edge, "--app="+address).Start()
			}
		}
	}
	return exec.Command("rundll32.exe", "url.dll,FileProtocolHandler", address).Start()
}

func main() {
	defaultOrigin := os.Getenv("CNC_API_ORIGIN")
	if defaultOrigin == "" {
		defaultOrigin = "http://127.0.0.1:18180"
	}
	api := flag.String("api", defaultOrigin, "Адрес API или локального конца туннеля")
	open := flag.Bool("open", true, "Открыть окно рабочего места")
	flag.Parse()
	upstream, err := url.Parse(*api)
	if err != nil || upstream.Host == "" || upstream.User != nil ||
		(upstream.Scheme != "https" && upstream.Scheme != "http") || (upstream.Path != "" && upstream.Path != "/") ||
		upstream.RawQuery != "" || upstream.Fragment != "" {
		log.Fatal("Укажите адрес API в формате https://server или http://127.0.0.1:порт")
	}
	listener, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		log.Fatal(err)
	}
	localHost := listener.Addr().String()
	origin := "http://" + localHost
	proxy := &httputil.ReverseProxy{Rewrite: func(request *httputil.ProxyRequest) { request.SetURL(upstream) },
		ErrorHandler: func(w http.ResponseWriter, r *http.Request, err error) {
			http.Error(w, "Нет связи с сервером расчётов. Проверьте адрес API и подключение к туннелю.", http.StatusBadGateway)
		},
	}
	files, err := fs.Sub(bundle, "dist")
	if err != nil {
		log.Fatal(err)
	}
	mux := http.NewServeMux()
	mux.Handle("/api/v1/", proxy)
	mux.Handle("/health", proxy)
	mux.Handle("/", http.FileServer(http.FS(files)))
	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != localHost || (r.Header.Get("Origin") != "" && r.Header.Get("Origin") != origin) || r.Header.Get("Sec-Fetch-Site") == "cross-site" {
			http.Error(w, "Запрос из другого приложения", http.StatusForbidden)
			return
		}
		mux.ServeHTTP(w, r)
	})
	fmt.Printf("ЧПУ.Технолог\nРабочее место %s\nСервер расчётов %s\nДля завершения закройте это окно.\n", origin, upstream)
	if *open {
		if err := openWindow(origin); err != nil {
			log.Printf("Откройте рабочее место в браузере: %s", origin)
		}
	}
	server := &http.Server{Handler: handler, ReadHeaderTimeout: 10 * time.Second}
	log.Fatal(server.Serve(listener))
}
