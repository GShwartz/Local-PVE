# Semaphore UI + what the Local-PVE playbooks need. Built by deploy-ansible.py (through
# Portainer's Docker API, or locally with --local) and tagged lpve/semaphore:<version>-<hash>,
# so a change here gives a new tag and the stack is redeployed with it.
ARG SEMAPHORE_TAG=v2.20.24
FROM semaphoreui/semaphore:${SEMAPHORE_TAG}

# Python packages, into Semaphore's Ansible venv (its pip is first on PATH, the venv is the
# semaphore user's). The base already has boto3, botocore, requests, pywinrm and paramiko.
COPY requirements.txt /tmp/lpve-requirements.txt
RUN pip3 install --no-cache-dir -r /tmp/lpve-requirements.txt

USER root

# Collections that the bundled Ansible package may lack or ship older (community.proxmox).
# /usr/share/ansible/collections comes before the package's own copies on Ansible's path.
COPY collections.yml /tmp/lpve-collections.yml
RUN ansible-galaxy collection install --upgrade -r /tmp/lpve-collections.yml \
        -p /usr/share/ansible/collections \
 && chmod -R a+rX /usr/share/ansible

# Trust the dev CA (step-ca on the Portainer VM): system store for git/curl, and certifi's
# bundle for Python (requests, proxmoxer, boto3 use certifi, not the system store).
COPY lpve-dev-ca.crt /usr/local/share/ca-certificates/lpve-dev-ca.crt
RUN apk add --no-cache ca-certificates \
 && update-ca-certificates \
 && cat /usr/local/share/ca-certificates/lpve-dev-ca.crt >> "$(python3 -m certifi)"

# ARA callback at a fixed path, so ansible.cfg can point at it.
RUN ln -s "$(python3 -m ara.setup.callback_plugins)" /opt/lpve-ara-callback

LABEL org.opencontainers.image.title="lpve/semaphore" \
      org.opencontainers.image.description="Semaphore UI with Proxmox, Windows, S3 and ARA support for Local-PVE"

USER 1001
