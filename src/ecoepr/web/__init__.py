"""The local web application. Phase 3.

Server-rendered templates rather than a React build. The PRD allows either and
asks for "a single command to run, and a one-file build for the pilot
machine": a Jinja template needs no npm, no bundler and no build step, which
is the difference between a pilot machine that runs `ecoepr` and one that
needs a toolchain installed first.
"""
