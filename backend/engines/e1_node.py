class ResourceNode:
    def __init__(self, resource_id, data):
        self.resource_id = str(resource_id)
        self.data = dict(data)
        self.prev = None
        self.next = None
