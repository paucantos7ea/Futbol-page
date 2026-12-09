import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false, message: "" };

  static getDerivedStateFromError(error: Error): State {
    return {
      hasError: true,
      message: error?.message || "Error inesperado al renderizar la vista.",
    };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("ErrorBoundary capturó un error de renderizado:", error, info);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-8 text-center space-y-4">
          <div className="inline-flex items-center gap-2 text-base font-bold text-rose-300">
            <AlertTriangle className="h-5 w-5" />
            Se produjo un error inesperado en esta pantalla
          </div>
          <p className="text-xs font-mono text-rose-200/80">{this.state.message}</p>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="inline-flex items-center gap-2 rounded-lg border border-rose-500/40 bg-rose-500/20 px-4 py-2 text-xs font-semibold text-rose-200 hover:bg-rose-500/30"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Recargar página
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
