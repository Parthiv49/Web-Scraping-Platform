"""
Proxy Manager - Handle proxy rotation and management
"""
import asyncio
import logging
from typing import Dict, Any, List, Optional
from dataclasses import dataclass
import random

logger = logging.getLogger(__name__)


@dataclass
class ProxyConfig:
    """Proxy configuration"""
    server: str
    username: Optional[str] = None
    password: Optional[str] = None
    bypass: Optional[str] = None


# Global instance for standalone usage
_proxy_manager_instance = None


def get_proxy_manager() -> "ProxyManager":
    """Get the global proxy manager instance"""
    global _proxy_manager_instance
    if _proxy_manager_instance is None:
        _proxy_manager_instance = ProxyManager()
    return _proxy_manager_instance


class ProxyManager:
    """Manage proxy rotation for scraping"""
    
    def __init__(self):
        self.current_proxy: Optional[ProxyConfig] = None
        self.proxy_list: List[ProxyConfig] = []
        self.usage_count: Dict[str, int] = {}
        self.failed_proxies: set = set()
    
    def add_proxy(self, proxy: ProxyConfig):
        """Add a proxy to the pool"""
        self.proxy_list.append(proxy)
        self.usage_count[proxy.server] = 0
    
    def add_proxy_from_string(self, proxy_str: str):
        """
        Add proxy from string format:
        - http://host:port
        - http://user:pass@host:port
        - socks5://host:port
        """
        import re
        
        # Parse auth credentials
        match = re.match(r'(?:(\w+)://)?(?:([^:@]+):([^:@]+)@)?([^:/]+)(?::(\d+))?', proxy_str)
        if match:
            scheme = match.group(1) or 'http'
            username = match.group(2)
            password = match.group(3)
            host = match.group(4)
            port = match.group(5)
            
            server = f"{scheme}://{host}:{port}" if port else f"{scheme}://{host}"
            
            proxy = ProxyConfig(
                server=server,
                username=username,
                password=password
            )
            self.add_proxy(proxy)
    
    async def get_proxy(self) -> Optional[Dict[str, Any]]:
        """Get the next proxy with rotation"""
        if not self.proxy_list:
            return None
        
        # Filter out failed proxies
        available = [p for p in self.proxy_list if p.server not in self.failed_proxies]
        
        if not available:
            # Reset failed list if all proxies failed
            logger.warning("All proxies failed, resetting failed list")
            available = self.proxy_list
            self.failed_proxies.clear()
        
        # Round-robin with randomization
        proxy = random.choice(available) if len(available) > 1 else available[0]
        self.current_proxy = proxy
        self.usage_count[proxy.server] += 1
        
        result = {"server": proxy.server}
        if proxy.username:
            result["username"] = proxy.username
        if proxy.password:
            result["password"] = proxy.password
        if proxy.bypass:
            result["bypass"] = proxy.bypass
        
        return result
    
    def mark_proxy_failed(self, proxy_server: str):
        """Mark a proxy as failed"""
        self.failed_proxies.add(proxy_server)
        logger.warning(f"Marked proxy as failed: {proxy_server}")
    
    def get_stats(self) -> Dict[str, Any]:
        """Get proxy usage statistics"""
        return {
            "total_proxies": len(self.proxy_list),
            "active_proxies": len([p for p in self.proxy_list if p.server not in self.failed_proxies]),
            "failed_proxies": len(self.failed_proxies),
            "usage_counts": self.usage_count,
            "current_proxy": self.current_proxy.server if self.current_proxy else None
        }
    
    def clear_failed(self):
        """Clear the failed proxies list"""
        self.failed_proxies.clear()
        logger.info("Cleared failed proxies list")
    
    async def get_proxy_context(self) -> Dict[str, Any]:
        """Get full proxy context configuration for browser"""
        proxy_config = await self.get_proxy()
        if proxy_config:
            # If we have a proxy, we should ideally use its local timezone/locale
            # For now, default to None to let browser_config use its smarter defaults
            return {
                "proxy": proxy_config,
                "timezone": None,
                "locale": None,
                "geolocation": None
            }
        return {
            "proxy": None,
            "timezone": None, 
            "locale": None,
            "geolocation": None
        }
    
    async def test_proxy(self, proxy_server: str, test_url: str = "https://httpbin.org/ip") -> bool:
        """Test if a proxy is working"""
        try:
            import httpx
            async with httpx.AsyncClient(proxies=proxy_server, timeout=10.0) as client:
                resp = await client.get(test_url)
                return resp.status_code == 200
        except Exception as e:
            logger.error(f"Proxy test failed: {e}")
            return False
    
    async def test_all_proxies(self, test_url: str = "https://httpbin.org/ip") -> Dict[str, bool]:
        """Test all proxies and return status"""
        results = {}
        tasks = []
        
        for proxy in self.proxy_list:
            task = self.test_proxy(proxy.server, test_url)
            tasks.append((proxy.server, task))
        
        for server, task in tasks:
            results[server] = await task
        
        return results


# Free proxy sources (for demo purposes)
FREE_PROXY_LISTS = [
    "https://raw.githubusercontent.com/TheSpeedX/SOCKS-List/master/http.txt",
    "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/http.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt",
]


async def fetch_free_proxies() -> List[str]:
    """Fetch free proxy list from public sources"""
    import httpx
    
    proxies = []
    for url in FREE_PROXY_LISTS:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url, follow_redirects=True)
                if resp.status_code == 200:
                    text = resp.text
                    for line in text.split('\n'):
                        line = line.strip()
                        if line and ':' in line:
                            proxies.append(line)
        except Exception as e:
            logger.debug(f"Failed to fetch proxies from {url}: {e}")
    
    return proxies[:50]  # Limit to 50 proxies
