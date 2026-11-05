// Express test fixture with positive and negative cases
const express = require('express');
const app = express();
const router = express.Router();
const customRouter = express.Router();

// Positive 1: Standard app.get
app.get('/api/v1/health', (req, res) => {
    res.json({ status: 'ok' });
});

// Positive 2: Standard app.post
app.post('/api/v1/users', (req, res) => {
    res.status(201).send();
});

// Positive 3: Standard router.put
router.put('/api/v1/orders/:id', (req, res) => {
    res.send();
});

// Positive 4: Recognized custom router delete (bound to express.Router())
customRouter.delete('/api/v1/items/:id', (req, res) => {
    res.status(204).send();
});

// Negative 1: Event listener (must NOT be treated as route or topic)
const EventEmitter = require('events');
const emitter = new EventEmitter();
emitter.on('data', (chunk) => {
    console.log(chunk);
});
emitter.emit('close');

// Negative 2: Socket call (must NOT be treated as topic)
socket.on('message', (msg) => {
    socket.send('ack');
});

// Negative 3: Unrelated object with .get() or .post() (e.g. Map or Cache)
const cache = new Map();
cache.get('/unrelated/cached/key');
const store = { get: (k) => k };
store.get('/another/non/route');
