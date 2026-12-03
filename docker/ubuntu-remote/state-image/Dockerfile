# Pizzabi runner state is encrypted before this image is built.
# Never COPY plaintext archives, agent credentials, or age identity files here.
FROM scratch

LABEL org.opencontainers.image.title="Pizzabi Encrypted Runner State"
LABEL org.opencontainers.image.description="Encrypted, versioned Pizzabi remote runner state snapshot."
LABEL org.opencontainers.image.source="https://github.com/imanpr33trai/pizzabi-rdp"

COPY state/ /state/

# The image is used as an immutable file bundle; restore jobs create it but never start it.
CMD ["/bin/sh"]
