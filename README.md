# whyslowpc

`whyslowpc` collects read-only system metrics so a local rule engine can explain why a computer is slow, with optional AI later. Its background sampling target is under 0.5% average CPU, under 40 MB RAM, under 1 MB disk writes per hour, and zero network use by default. The collector samples every five seconds and retains at most ten minutes in memory. Run `whyslowpc top` for a live process view.
