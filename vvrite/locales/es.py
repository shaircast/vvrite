"""Spanish locale strings for vvrite."""

strings = {
    "common": {
        "grant": "Conceder",
        "retry": "Reintentar",
        "dismiss": "Cerrar",
        "download": "Descargar",
        "later": "Más tarde",
        "back": "Atrás",
        "next": "Siguiente",
        "done": "Listo",
        "open": "Abrir",
        "change": "Cambiar",
        "ok": "OK",
        "system_default": "Predeterminado del sistema",
        "automatic": "Automático",
        "get_started": "Comenzar",
    },
    "errors": {
        "recording_active": "La grabación ya está en curso.",
        "microphone_stop": "No se pudo detener la entrada del micrófono.",
        "clipboard_changed": "El portapapeles cambió antes de escribir el texto.",
    },
    "status": {
        "ready": "Listo",
        "recording": "Grabando...",
        "transcribing": "Transcribiendo...",
        "loading_model": "Cargando modelo...",
        "waiting_permissions": "Esperando permisos...",
        "error_model": "Error: modelo fallido",
    },
    "onboarding": {
        "welcome": {
            "subtitle": "Voz a texto, al instante.",
        },
        "language": {
            "title": "Idioma",
        },
        "permissions": {
            "title": "Permisos",
            "accessibility": "Accesibilidad",
            "accessibility_desc": "Para tecla de acceso rápido global",
            "drag_hint": "Arrastra este elemento a la lista de Accesibilidad.",
            "microphone": "Micrófono",
            "microphone_desc": "Para grabación de voz",
            "granted": "Concedido",
            "not_granted": "No concedido",
        },
        "hotkey": {
            "title": "Tecla de acceso rápido",
            "subtitle": "Presiona para iniciar/detener la grabación",
        },
        "retract": {
            "title": "Corrección rápida",
            "subtitle": "Elimina opcionalmente el último dictado con un atajo global",
            "enable": "Activar atajo para retractar último dictado",
            "hint": "Funciona una vez para el resultado de dictado más reciente",
        },
        "model": {
            "title": "Modelo",
            "checking_size": "Verificando tamaño...",
            "size_gb": "~{size_gb:.1f} GB de descarga",
            "size_unknown": "Tamaño desconocido",
            "downloading": "Descargando...",
            "loading": "Cargando modelo...",
            "ready": "¡Modelo listo!",
            "failed_after_retries": "La carga del modelo falló después de 3 intentos",
        },
    },
    "settings": {
        "title": "Ajustes",
        "language": {
            "title": "Idioma",
            "ui_language": "Interfaz",
            "asr_language": "Reconocimiento",
            "restart_message": "Reinicia vvrite para aplicar los cambios de idioma.",
            "restart_now": "Reiniciar ahora",
        },
        "shortcut": {
            "title": "Atajo",
        },
        "tabs": {
            "general": "General",
            "audio": "Audio",
            "language": "Idioma",
            "system": "Sistema",
        },
        "recording": {
            "title": "Modo de grabación",
            "mode": "Modo",
            "toggle": "Alternar",
            "push_to_talk": "Pulsar para hablar",
            "toggle_shortcut": "Atajo",
            "ptt_shortcut": "Tecla de pulsar para hablar",
            "toggle_hint": "Presiona una vez para iniciar y de nuevo para detener.",
            "ptt_hint": "Mantén pulsada la tecla para grabar y suéltala para transcribir.",
        },
        "startup": {
            "title": "Inicio y actualizaciones",
        },
        "correction": {
            "title": "Corrección",
            "enable": "Activar atajo para retractar último dictado",
            "hint": "Elimina el resultado de dictado pegado más recientemente",
        },
        "microphone": {
            "title": "Micrófono",
        },
        "model": {
            "title": "Modelo",
        },
        "custom_words": {
            "title": "Palabras personalizadas",
            "placeholder": "MLX, Qwen, vvrite",
            "hint": "Palabras separadas por comas para mejorar la precisión del reconocimiento",
        },
        "sound": {
            "title": "Sonido",
            "start": "Inicio",
            "stop": "Detener",
            "custom": "Personalizado...",
            "hint": "Ajustar el deslizador reproduce automáticamente el sonido seleccionado",
            "choose_file": "Elegir un archivo de sonido",
        },
        "permissions": {
            "title": "Permisos",
            "accessibility_checking": "Accesibilidad: verificando...",
            "microphone_checking": "Micrófono: verificando...",
            "accessibility_granted": "Accesibilidad: ✅ Concedido",
            "accessibility_not_granted": "Accesibilidad: ❌ No concedido",
            "microphone_granted": "Micrófono: ✅ Concedido",
            "microphone_not_granted": "Micrófono: ❌ No concedido",
        },
        "login": {
            "title": "Iniciar al iniciar sesión",
            "error": "No se pudo actualizar el inicio de sesión automático",
        },
        "update": {
            "title": "Buscar actualizaciones automáticamente",
        },
    },
    "menu": {
        "hotkey": "Atajo: {hotkey}",
        "microphone": "Micrófono: {microphone}",
        "settings": "Ajustes...",
        "check_updates": "Buscar actualizaciones...",
        "quit": "Salir de vvrite",
    },
    "alerts": {
        "permissions_required": {
            "title": "Permisos requeridos",
            "message": "vvrite necesita los siguientes permisos:\n\n{permissions}\n\nHaz clic en 'Conceder' para abrir cada diálogo de permisos.",
            "accessibility": "Accesibilidad (para tecla de acceso rápido global)",
            "microphone": "Micrófono (para grabación de voz)",
        },
        "model_failed": {
            "title": "Error al cargar el modelo",
        },
    },
    "overlay": {
        "transcribing": "Transcribiendo...",
    },
    "widgets": {
        "press_shortcut": "Presiona un atajo...",
    },
}
