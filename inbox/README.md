# inbox

Each capture workflow drops one small pointer file here after it has saved its
screenshot. The GitHub Action reads the pointer, stores the values it finds in
the PDF under `data/`, and removes the pointer. A pointer that cannot be read
is moved to `inbox/failed/` with the reason.
