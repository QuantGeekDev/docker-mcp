"""
Simple Hello World module for docker-mcp.
"""

def say_hello():
    """
    Prints a hello world message.
    
    Returns:
        str: The hello world message
    """
    return "Hello, Docker MCP World!"

if __name__ == "__main__":
    print(say_hello())