# Install the agent

The agent runs on every node.

## Set the kubeconfig

Point the CLI to your cluster first, for example:

```bash
export KUBECONFIG={PATH_TO_KUBECONFIG_FILE}
```

Then check the connection.

### Check the version

Run the following command:

```bash
agent version
```

The command prints the version.

## Remove the agent

Delete the namespace.
