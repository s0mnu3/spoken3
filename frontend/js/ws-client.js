/**
 * WebSocket session client bridging the mobile PWA and FastAPI backend.
 */
export class SessionSocket {
  constructor(handlers) {
    this.handlers = handlers;
    this.ws = null;
  }

  connect() {
    return new Promise((resolve, reject) => {
      const proto = location.protocol === "https:" ? "wss:" : "ws:";
      const url = `${proto}//${location.host}/ws/session`;
      const ws = new WebSocket(url);
      this.ws = ws;

      ws.onopen = () => resolve();
      ws.onerror = () => reject(new Error("无法连接到后端 WebSocket 服务"));
      ws.onclose = () => {
        if (this.ws === ws) {
          this.ws = null;
          this.handlers.onClose?.();
        }
      };
      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          this.handlers.onMessage?.(msg);
        } catch {}
      };
    });
  }

  send(payload) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(payload));
    }
  }

  close() {
    if (this.ws) {
      try {
        this.send({ type: "stop" });
      } catch {}
      try {
        this.ws.close();
      } catch {}
      this.ws = null;
    }
  }
}
