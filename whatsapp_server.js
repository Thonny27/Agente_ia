const fs = require('fs');
const path = require('path');
const express = require('express');
const pino = require('pino');
const qrcode = require('qrcode-terminal');

const app = express();
app.use(express.json());

const port = process.env.PORT || 3000;
const host = '127.0.0.1';
const AUTH_DIR = path.join(__dirname, 'baileys_auth');

let sock = null;
let wspReady = false;
let wspState = 'initializing'; // initializing | qr | ready | disconnected
let currentQr = null;
let connectedNumber = null;
let lastError = null;
let reconnectTimer = null;

async function iniciarBaileys() {
    try {
        const baileys = await import('@whiskeysockets/baileys');
        const makeWASocket = baileys.makeWASocket || baileys.default;
        const {
            useMultiFileAuthState,
            DisconnectReason,
            fetchLatestBaileysVersion,
            Browsers
        } = baileys;

        fs.mkdirSync(AUTH_DIR, { recursive: true });
        const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);

        let version;
        try {
            const latest = await fetchLatestBaileysVersion();
            version = latest.version;
        } catch (vErr) {
            console.warn('[WARN] No se pudo consultar última versión WA, usando por defecto:', vErr.message);
        }

        wspReady = false;
        wspState = 'initializing';
        lastError = null;

        sock = makeWASocket({
            auth: state,
            version,
            logger: pino({ level: 'silent' }),
            browser: Browsers.ubuntu('Temanyo'),
            markOnlineOnConnect: false,
            syncFullHistory: false
        });

        sock.ev.on('creds.update', saveCreds);

        sock.ev.on('connection.update', (update) => {
            const { connection, lastDisconnect, qr } = update;

            if (qr) {
                wspReady = false;
                wspState = 'qr';
                currentQr = qr;
                connectedNumber = null;
                lastError = null;
                console.log('\n======================================================');
                console.log('¡Escanea este código QR con tu WhatsApp para vincular!');
                console.log('======================================================\n');
                qrcode.generate(qr, { small: true });
            }

            if (connection === 'open') {
                wspReady = true;
                wspState = 'ready';
                currentQr = null;
                lastError = null;
                try {
                    const rawId = sock.user && sock.user.id ? sock.user.id : '';
                    connectedNumber = rawId.split(':')[0].split('@')[0] || null;
                } catch (_) {
                    connectedNumber = null;
                }
                console.log(`✅ WhatsApp (Baileys) listo y conectado${connectedNumber ? ` (+${connectedNumber})` : ''}. Sin Chrome.`);
            }

            if (connection === 'close') {
                wspReady = false;
                connectedNumber = null;
                const statusCode = lastDisconnect?.error?.output?.statusCode;
                const isLoggedOut = statusCode === DisconnectReason.loggedOut;

                if (isLoggedOut) {
                    wspState = 'disconnected';
                    lastError = 'Sesión cerrada desde el teléfono (LOGOUT). Limpiando credenciales...';
                    console.warn('⚠️ Sesión cerrada (LOGOUT). Borrando baileys_auth para generar nuevo QR...');
                    try {
                        fs.rmSync(AUTH_DIR, { recursive: true, force: true });
                    } catch (_) {}
                } else {
                    wspState = 'disconnected';
                    lastError = `Conexión interrumpida (código ${statusCode || 'desconocido'}). Reconectando...`;
                    console.warn(`⚠️ Conexión cerrada (código ${statusCode}). Reintentando en 4s...`);
                }

                if (reconnectTimer) clearTimeout(reconnectTimer);
                reconnectTimer = setTimeout(() => {
                    iniciarBaileys();
                }, 4000);
            }
        });
    } catch (err) {
        wspReady = false;
        wspState = 'disconnected';
        lastError = err.message || String(err);
        console.error('❌ Error iniciando Baileys:', err);
        if (reconnectTimer) clearTimeout(reconnectTimer);
        reconnectTimer = setTimeout(() => {
            iniciarBaileys();
        }, 5000);
    }
}

// Endpoint interno de estado (útil para diagnósticos del servidor)
app.get('/status', (req, res) => {
    res.json({
        online: true,
        engine: 'baileys',
        ready: wspReady,
        state: wspState,
        qr: wspReady ? null : currentQr,
        number: connectedNumber,
        error: lastError
    });
});

// Endpoint para enviar mensaje
app.post('/send', async (req, res) => {
    try {
        const { numero, mensaje } = req.body;

        if (!numero || !mensaje) {
            return res.status(400).json({ error: 'Falta número o mensaje' });
        }

        if (!wspReady || !sock) {
            return res.status(503).json({
                error: wspState === 'qr'
                    ? 'WhatsApp pendiente de vincular en el servidor.'
                    : 'WhatsApp reconectando. Intenta nuevamente en unos segundos.'
            });
        }

        // Limpiamos el número y normalizamos móviles de Perú (9 dígitos -> 51 + 9 dígitos)
        let numeroLimpio = String(numero).replace(/\D/g, '');
        if (numeroLimpio.length === 9 && numeroLimpio.startsWith('9')) {
            numeroLimpio = '51' + numeroLimpio;
        }

        let jid = `${numeroLimpio}@s.whatsapp.net`;
        try {
            const [result] = await sock.onWhatsApp(numeroLimpio);
            if (result && result.exists && result.jid) {
                jid = result.jid;
            }
        } catch (lookupErr) {
            console.warn('[WARN] onWhatsApp fallback:', lookupErr.message);
        }

        console.log(`[API Baileys] Enviando mensaje a ${jid}...`);
        const sent = await sock.sendMessage(jid, { text: String(mensaje) });

        res.json({
            success: true,
            messageId: sent?.key?.id || 'Enviado con éxito',
            chatId: jid
        });
    } catch (error) {
        console.error('❌ Error enviando mensaje:', error);
        res.status(500).json({ error: error.message || 'Error interno enviando mensaje' });
    }
});

app.listen(port, host, () => {
    console.log(`🚀 API Local de WhatsApp (Baileys sin Chrome) corriendo en http://${host}:${port}`);
    console.log('⏳ Iniciando conexión liviana con WhatsApp...');
    iniciarBaileys();
});

function shutdown(signal) {
    console.log(`🛑 Recibido ${signal}, cerrando servidor WhatsApp...`);
    if (reconnectTimer) clearTimeout(reconnectTimer);
    try {
        if (sock && sock.ws) sock.ws.close();
    } catch (_) {}
    process.exit(0);
}
process.on('SIGINT', () => shutdown('SIGINT'));
process.on('SIGTERM', () => shutdown('SIGTERM'));
