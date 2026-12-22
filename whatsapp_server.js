const express = require('express');
const { Client, LocalAuth } = require('whatsapp-web.js');
const qrcode = require('qrcode-terminal');

const app = express();
app.use(express.json());

const port = process.env.PORT || 3000;
const host = '127.0.0.1';

let wspReady = false;
let wspState = 'initializing'; // initializing | qr | authenticated | ready | disconnected | auth_failure
let currentQr = null;
let connectedNumber = null;
let lastError = null;
let reconnecting = false;

// Inicializa el cliente de WhatsApp usando autenticación local (guarda la sesión)
const client = new Client({
    authStrategy: new LocalAuth(),
    puppeteer: {
        headless: true,
        protocolTimeout: 0, // Evita Page.navigate timed out
        args: [
            '--no-sandbox',
            '--disable-setuid-sandbox',
            '--disable-dev-shm-usage',
            '--disable-accelerated-2d-canvas',
            '--no-first-run',
            '--no-default-browser-check',
            '--disable-gpu',
            '--disable-extensions',
            '--disable-default-apps',
            '--disable-background-networking',
            '--disable-sync',
            '--disable-translate',
            '--metrics-recording-only',
            '--mute-audio',
            '--disable-component-extensions-with-background-pages',
            '--js-flags=--max-old-space-size=256'
        ]
    }
});

client.on('loading_screen', (percent, message) => {
    console.log(`⏳ Cargando WhatsApp Web: ${percent}% (${message})`);
});

client.on('qr', (qr) => {
    wspReady = false;
    wspState = 'qr';
    currentQr = qr;
    connectedNumber = null;
    lastError = null;
    console.log('\n======================================================');
    console.log('¡Escanea este código QR con tu WhatsApp para iniciar!');
    console.log('======================================================\n');
    qrcode.generate(qr, { small: true });
});

client.on('authenticated', () => {
    wspState = 'authenticated';
    currentQr = null;
    lastError = null;
    console.log('✅ Sesión autenticada correctamente.');
});

client.on('ready', () => {
    wspReady = true;
    wspState = 'ready';
    currentQr = null;
    lastError = null;
    reconnecting = false;
    try {
        connectedNumber = client.info && client.info.wid ? client.info.wid.user : null;
    } catch (_) {
        connectedNumber = null;
    }
    console.log(`✅ Cliente de WhatsApp listo y conectado${connectedNumber ? ` (+${connectedNumber})` : ''}.`);
});

client.on('auth_failure', (msg) => {
    wspReady = false;
    wspState = 'auth_failure';
    lastError = String(msg || 'Error de autenticación');
    console.error('❌ Error de autenticación:', msg);
});

client.on('disconnected', (reason) => {
    wspReady = false;
    wspState = 'disconnected';
    connectedNumber = null;
    lastError = `Sesión desconectada (${reason})`;
    console.warn('⚠️ Cliente de WhatsApp desconectado:', reason);
    if (!reconnecting) {
        reconnecting = true;
        setTimeout(() => {
            console.log('🔄 Reintentando inicializar cliente de WhatsApp...');
            wspState = 'initializing';
            client.initialize().catch((err) => {
                lastError = err.message;
                console.error('❌ Error al reinicializar:', err.message);
            }).finally(() => {
                reconnecting = false;
            });
        }, 5000);
    }
});

// Iniciamos el cliente de WhatsApp
client.initialize().catch((err) => {
    wspReady = false;
    wspState = 'disconnected';
    lastError = err.message || String(err);
    console.error('❌ Error iniciando cliente de WhatsApp:', err);
});

// Endpoint de estado y QR en vivo para el panel administrativo
app.get('/status', (req, res) => {
    res.json({
        online: true,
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

        if (!wspReady) {
            return res.status(503).json({
                error: wspState === 'qr'
                    ? 'WhatsApp desconectado: escanea el código QR desde el panel.'
                    : 'WhatsApp aún se está conectando. Intenta en unos segundos.'
            });
        }

        // Limpiamos el número y normalizamos móviles de Perú (9 dígitos -> 51 + 9 dígitos)
        let numeroLimpio = String(numero).replace(/\D/g, '');
        if (numeroLimpio.length === 9 && numeroLimpio.startsWith('9')) {
            numeroLimpio = '51' + numeroLimpio;
        }

        let chatId = `${numeroLimpio}@c.us`;
        try {
            const numberDetails = await client.getNumberId(numeroLimpio);
            if (numberDetails && numberDetails._serialized) {
                chatId = numberDetails._serialized;
            }
        } catch (lookupErr) {
            console.warn('[WARN] getNumberId fallback:', lookupErr.message);
        }

        console.log(`[API] Enviando mensaje a ${chatId}...`);
        await client.sendMessage(chatId, mensaje);

        res.json({ success: true, messageId: 'Enviado con éxito', chatId });
    } catch (error) {
        console.error('❌ Error enviando mensaje:', error);
        res.status(500).json({ error: error.message || 'Error interno enviando mensaje' });
    }
});

app.listen(port, host, () => {
    console.log(`🚀 API Local de WhatsApp corriendo en http://${host}:${port}`);
    console.log('⏳ Esperando a que el cliente de WhatsApp inicie...');
});

// Cierre limpio para evitar procesos zombis de Chrome consumiendo 99% RAM/CPU al reiniciar PM2
async function shutdown(signal) {
    console.log(`🛑 Recibido ${signal}, cerrando navegador Chrome limpiamente...`);
    try {
        await client.destroy();
    } catch (e) {
        console.error('Error cerrando cliente:', e.message);
    }
    process.exit(0);
}
process.on('SIGINT', () => shutdown('SIGINT'));
process.on('SIGTERM', () => shutdown('SIGTERM'));
