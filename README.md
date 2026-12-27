# hookreel

Record, replay and diff local webhook deliveries with a small reverse proxy.

## Install

```
pip install hookreel
```

## Usage

```
hookreel listen --to http://localhost:8000   # proxy on port 4040, records every request
hookreel list                                # recent deliveries
hookreel show 14                             # full request and response
hookreel replay 14                           # send delivery 14 to the app again
hookreel diff 14 19                          # structural JSON differences
```

A replay sends the recorded bytes and headers unchanged, so provider signatures still verify unless the
provider's check enforces a timestamp tolerance.
