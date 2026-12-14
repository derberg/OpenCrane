# Install the agent

The agent runs on every node.

## Create the Agent resource

Create the `Agent` resource with the following content:

```yaml
apiVersion: example.com/v1
kind: Agent
metadata:
  name: agent
spec:
  replicas: 2
```

Then apply it with kubectl.

## Remove the agent

Delete the namespace.
